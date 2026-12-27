import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from epistat import embeddings


@pytest.fixture
def model(tmp_path):
    (tmp_path / "config").mkdir()
    folder = tmp_path / ".models/multilingual-e5-small"
    files = {}
    for name in ("config.json", "tokenizer.json", "modules.json", "1_Pooling/config.json", "model.safetensors"):
        file = folder / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"fixture:" + name.encode())
        files[name] = hashlib.sha256(file.read_bytes()).hexdigest()
    (folder / "model_manifest.json").write_text(json.dumps({"model_id": embeddings.MODEL_ID,
                                                          "revision": embeddings.REVISION, "files": files}), encoding="utf-8")
    config = {"model_id": embeddings.MODEL_ID, "revision": embeddings.REVISION, "dimensions": 384,
              "chunk_tokens": 384, "overlap": 64, "python": sys.executable, "model_path": ".models/multilingual-e5-small"}
    (tmp_path / "config/knowledge.json").write_text(json.dumps(config), encoding="utf-8")
    return tmp_path


def test_model_identity_pin_and_file_sha_are_mandatory(model):
    config = embeddings.knowledge_config(model)
    assert embeddings.model_identity(config)["revision"] == embeddings.REVISION
    (model / ".models/multilingual-e5-small/model.safetensors").write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="SHA-256"):
        embeddings.model_identity(config)


def test_manifest_cannot_escape_model_folder(model):
    file = model / ".models/multilingual-e5-small/model_manifest.json"
    manifest = json.loads(file.read_text())
    manifest["files"]["../../outside"] = "bad"
    file.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RuntimeError, match="SHA-256"):
        embeddings.model_identity(embeddings.knowledge_config(model))


def test_worker_is_forced_offline_and_uses_configured_python(model, monkeypatch):
    seen = {}
    def run(args, **kwargs):
        seen.update(args=args, **kwargs)
        return SimpleNamespace(returncode=0, stdout='{"identity": {}}')
    monkeypatch.setattr(embeddings.subprocess, "run", run)
    assert embeddings.embedding_request(model, "identity") == {"identity": {}}
    assert seen["args"][0] == sys.executable
    assert all(seen["env"][key] == "1" for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"))
    assert json.loads(seen["input"])["operation"] == "identity"


def fake_encoder(model, monkeypatch):
    identity = embeddings.model_identity(embeddings.knowledge_config(model))
    calls = []
    def request(root, operation, **kwargs):
        calls.append(kwargs)
        vector = [1.0] + [0.0] * 383
        return {"identity": identity, "vectors": [vector for _ in kwargs["texts"]]}
    monkeypatch.setattr(embeddings, "embedding_request", request)
    return calls


def test_only_public_vectors_are_shared_and_reused(model, monkeypatch):
    calls = fake_encoder(model, monkeypatch)
    vectors, identity = embeddings.encode_vectors(model, ["public source", "private draft"], public_flags=[True, False])
    assert vectors.shape == (2, 384)
    assert len(list((model / "library/vectors").rglob("*.json"))) == 1
    embeddings.encode_vectors(model, ["public source"], public_flags=[True])
    assert len(calls) == 1
    embeddings.encode_vectors(model, ["private draft"])
    assert len(calls) == 2


def test_corrupt_shared_vector_is_not_silently_recomputed(model, monkeypatch):
    calls = fake_encoder(model, monkeypatch)
    embeddings.encode_vectors(model, ["public source"], public_flags=[True])
    cache = embeddings._long_path(next((model / "library/vectors").rglob("*.json")))
    value = json.loads(cache.read_text())
    value["vector"] = [0.0, 1.0] + [0.0] * 382
    cache.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(RuntimeError, match="cache identity mismatch"):
        embeddings.encode_vectors(model, ["public source"], public_flags=[True])
    assert len(calls) == 1


@pytest.mark.parametrize("vector", [[1, 0], [2.0] + [0.0] * 383, [float("nan")] + [0.0] * 383])
def test_invalid_vectors_fail_shape_or_normalization(model, monkeypatch, vector):
    identity = embeddings.model_identity(embeddings.knowledge_config(model))
    monkeypatch.setattr(embeddings, "embedding_request", lambda *a, **k: {"identity": identity, "vectors": [vector]})
    with pytest.raises(RuntimeError, match="shape|finite"):
        embeddings.encode_vectors(model, ["test"])


def test_missing_model_is_explicit(model):
    (model / ".models/multilingual-e5-small/model_manifest.json").unlink()
    with pytest.raises(RuntimeError, match="manifest is missing"):
        embeddings.embedding_request(model, "identity")


class CharTokenizer:
    def encode(self, text, add_special_tokens=True):
        return list(range(len(text) + (2 if add_special_tokens else 0)))

    def num_special_tokens_to_add(self, pair=False):
        return 2

    def __call__(self, text, **kwargs):
        return {"offset_mapping": [(i, i + 1) for i in range(len(text))]}


def test_worker_chunks_count_prefix_tokens_and_exact_overlap(model, monkeypatch):
    tokenizer = CharTokenizer()
    seen = {}
    def load(path, **kwargs):
        seen.update(kwargs)
        return tokenizer
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(AutoTokenizer=SimpleNamespace(from_pretrained=load)))
    text = "缺失数据" * 200
    result = embeddings._worker({"config": embeddings.knowledge_config(model), "operation": "chunk", "texts": [text]})
    pieces = result["chunks"][0]
    assert all(p["token_count"] <= 384 and p["text"] == text[p["start"]:p["end"]] for p in pieces)
    assert all(b["start"] == a["end"] - 64 for a, b in zip(pieces, pieces[1:]))
    assert seen["local_files_only"] is True and seen["trust_remote_code"] is False


def test_worker_rejects_query_truncation_and_uses_e5_prefix(model, monkeypatch):
    tokenizer = CharTokenizer()
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(AutoTokenizer=SimpleNamespace(from_pretrained=lambda *a, **k: tokenizer)))
    seen = {}
    class Model:
        def __init__(self, path, **kwargs):
            seen.update(kwargs)
        def encode(self, texts, **kwargs):
            seen.update(texts=texts, **kwargs)
            return np.asarray([[1.0] + [0.0] * 383] * len(texts))
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=Model))
    config = embeddings.knowledge_config(model)
    with pytest.raises(ValueError, match="384 tokens"):
        embeddings._worker({"config": config, "operation": "encode", "texts": ["词" * 384], "kind": "query"})
    result = embeddings._worker({"config": config, "operation": "encode", "texts": ["不等概率抽样"], "kind": "query"})
    assert seen["texts"] == ["query: 不等概率抽样"]
    assert seen["device"] == "cpu" and seen["normalize_embeddings"] is True
    assert len(result["vectors"][0]) == 384
