"""Offline E5 worker in an isolated environment; never downloads a model."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

MODEL_ID = "intfloat/multilingual-e5-small"
REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
DIMENSIONS = 384


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _long_path(path):
    """Permit deeply nested immutable caches on Windows without system changes."""
    path = Path(path).resolve()
    if os.name == "nt" and not str(path).startswith("\\\\?\\"):
        return Path("\\\\?\\" + str(path))
    return path


def knowledge_config(root):
    from epistat.documents import project_root
    root = project_root(Path(root))
    file = root / "config/knowledge.json"
    if not file.exists():
        raise RuntimeError("Knowledge environment is not configured; prepare it before hybrid indexing")
    config = json.loads(file.read_text(encoding="utf-8-sig"))
    config["project_root"] = str(root)
    for key in ("python", "model_path"):
        path = Path(config[key])
        config[key] = str((root / path).resolve() if not path.is_absolute() else path.resolve())
    if config.get("model_id") != MODEL_ID or config.get("revision") != REVISION or config.get("dimensions") != DIMENSIONS:
        raise RuntimeError("Knowledge configuration must use the pinned 384-dimensional multilingual E5 model")
    if config.get("chunk_tokens") != 384 or config.get("overlap") != 64:
        raise RuntimeError("Knowledge chunking must use 384 tokens and 64-token overlap")
    return config


def model_identity(config):
    folder = Path(config["model_path"]).resolve()
    path = folder / "model_manifest.json"
    if not path.is_file():
        raise RuntimeError("Local model manifest is missing; prepare the model first")
    raw = path.read_bytes()
    manifest = json.loads(raw)
    if manifest.get("model_id") != MODEL_ID or manifest.get("revision") != REVISION:
        raise RuntimeError("Local model identity differs from the fixed revision")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise RuntimeError("Local model file checksums are missing")
    required = {"config.json", "tokenizer.json", "modules.json", "1_Pooling/config.json", "model.safetensors"}
    if not required.issubset(files):
        raise RuntimeError("Local model manifest omits required model or tokenizer files")
    for name, expected in files.items():
        file = (folder / name).resolve()
        if not file.is_relative_to(folder) or not file.is_file() or _sha(file.read_bytes()) != expected:
            raise RuntimeError("Local model SHA-256 mismatch or missing file: " + name)
    identity = {"model_id": MODEL_ID, "revision": REVISION, "dimensions": DIMENSIONS,
                "manifest_sha256": _sha(raw), "chunk_tokens": 384, "overlap": 64,
                "normalization": "l2", "query_prefix": "query: ", "passage_prefix": "passage: "}
    identity["identity_sha256"] = _sha(json.dumps(identity, sort_keys=True).encode())
    return identity


def embedding_request(root, operation, **payload):
    config = knowledge_config(root)
    model_identity(config)  # Fail closed before launching the worker.
    if not Path(config["python"]).is_file():
        raise RuntimeError("Isolated knowledge Python is missing")
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1",
           "TOKENIZERS_PARALLELISM": "false", "PYTHONUTF8": "1"}
    proc = subprocess.run([config["python"], str(Path(__file__).resolve()), "--worker"],
                          input=json.dumps({"operation": operation, "config": config, **payload}, ensure_ascii=False),
                          capture_output=True, text=True, encoding="utf-8", env=env, timeout=600)
    if proc.returncode:
        raise RuntimeError("Offline embedding worker failed: " + proc.stderr[-2000:])
    try:
        return json.loads(proc.stdout)
    except ValueError as exc:
        raise RuntimeError("Embedding worker returned invalid JSON") from exc


def chunk_texts(root, texts, kind="passage"):
    if kind not in {"query", "passage"}:
        raise ValueError("Embedding kind must be query or passage")
    if kind == "passage":
        return embedding_request(root, "chunk", texts=texts)["chunks"]
    return embedding_request(root, "chunk", texts=texts, kind=kind)["chunks"]


def _validated_array(vectors, count):
    import numpy as np
    try:
        array = np.asarray(vectors, dtype=np.float32).reshape((count, DIMENSIONS))
    except (ValueError, TypeError) as exc:
        raise RuntimeError("Embedding vectors have an invalid 384-dimensional shape") from exc
    if not np.isfinite(array).all() or (len(array) and not np.allclose(np.linalg.norm(array, axis=1), 1, atol=1e-5)):
        raise RuntimeError("Embedding vectors must be finite, normalized, and 384-dimensional")
    return array


def encode_vectors(root, texts, kind="passage", public_flags=None):
    """Only public text vectors enter the shared cache; private text stays local."""
    from epistat.documents import project_root
    identity = model_identity(knowledge_config(root))
    flags = public_flags or [False] * len(texts)
    if len(flags) != len(texts):
        raise ValueError("Public vector flags must match text count")
    vectors, missing, locations = [None] * len(texts), [], []
    cache = project_root(Path(root)) / "library/vectors" / identity["identity_sha256"]
    for number, (text, public) in enumerate(zip(texts, flags)):
        text_sha = _sha((kind + ":" + text).encode("utf-8"))
        path = _long_path(cache / (text_sha + ".json"))
        if public and path.exists():
            value = json.loads(path.read_text(encoding="utf-8"))
            vector_digest = _sha(json.dumps(value.get("vector"), separators=(",", ":"), allow_nan=False).encode())
            if value.get("identity") != identity or value.get("text_sha256") != text_sha or value.get("vector_sha256") != vector_digest:
                raise RuntimeError("Shared public vector cache identity mismatch")
            vectors[number] = value["vector"]
        else:
            missing.append(text)
            locations.append((number, path if public else None, text_sha))
    if missing:
        result = embedding_request(root, "encode", texts=missing, kind=kind)
        if result.get("identity") != identity or len(result["vectors"]) != len(missing):
            raise RuntimeError("Embedding worker model identity or result count mismatch")
        _validated_array(result["vectors"], len(missing))  # Do not publish a poisoned cache entry.
        for (number, path, text_sha), vector in zip(locations, result["vectors"]):
            vectors[number] = vector
            if path:
                path.parent.mkdir(parents=True, exist_ok=True)
                value = {"identity": identity, "text_sha256": text_sha, "vector": vector,
                         "vector_sha256": _sha(json.dumps(vector, separators=(",", ":"), allow_nan=False).encode())}
                tmp = path.parent / (".tmp-" + uuid.uuid4().hex)
                tmp.write_text(json.dumps(value, allow_nan=False), encoding="utf-8")
                # Identical concurrent computation can replace the same immutable value.
                os.replace(tmp, path)
    array = _validated_array(vectors, len(texts))
    return array, identity


def _worker(request):
    config = request["config"]
    identity = model_identity(config)
    if request["operation"] == "identity":
        return {"identity": identity}
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(config["model_path"], local_files_only=True, trust_remote_code=False, use_fast=True)
    texts = request.get("texts")
    if not isinstance(texts, list) or any(not isinstance(t, str) for t in texts):
        raise ValueError("Embedding input must be a list of text strings")
    if request["operation"] == "chunk":
        kind = request.get("kind", "passage")
        if kind not in {"query", "passage"}:
            raise ValueError("Embedding kind must be query or passage")
        prefix = kind + ": "
        all_chunks = []
        prefix_tokens = len(tokenizer.encode(prefix, add_special_tokens=False))
        capacity = config["chunk_tokens"] - prefix_tokens - tokenizer.num_special_tokens_to_add(pair=False)
        for text in texts:
            offsets = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)["offset_mapping"]
            pieces, start = [], 0
            while start < len(offsets):
                end = min(start + capacity, len(offsets))
                begin_char, end_char = offsets[start][0], offsets[end - 1][1]
                piece = text[begin_char:end_char]
                # Prefix-boundary tokenization may differ by one token.
                while len(tokenizer.encode(prefix + piece)) > config["chunk_tokens"] and end > start + 1:
                    end -= 1
                    end_char = offsets[end - 1][1]
                    piece = text[begin_char:end_char]
                count = len(tokenizer.encode(prefix + piece))
                if count > config["chunk_tokens"]:
                    raise ValueError("A token cannot fit the prescribed chunk size")
                pieces.append({"start": begin_char, "end": end_char, "text": piece, "token_count": count})
                if end == len(offsets):
                    break
                start = max(start + 1, end - config["overlap"])
            all_chunks.append(pieces)
        return {"identity": identity, "chunks": all_chunks}
    if request["operation"] != "encode":
        raise ValueError("Unknown embedding operation")
    kind = request.get("kind", "passage")
    if kind not in {"query", "passage"}:
        raise ValueError("Embedding kind must be query or passage")
    prefixed = [kind + ": " + t for t in texts]
    if any(len(tokenizer.encode(t)) > config["chunk_tokens"] for t in prefixed):
        raise ValueError("Embedding input exceeds 384 tokens; explicit chunking is required")
    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer(config["model_path"], device="cpu", local_files_only=True, trust_remote_code=False)
    model.max_seq_length = config["chunk_tokens"]
    vectors = model.encode(prefixed, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
    return {"identity": identity, "vectors": vectors.tolist()}


if __name__ == "__main__":
    if sys.argv[1:] != ["--worker"]:
        raise SystemExit("Use --worker with JSON on stdin")
    print(json.dumps(_worker(json.load(sys.stdin)), ensure_ascii=False, allow_nan=False))
