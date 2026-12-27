args <- commandArgs(trailingOnly = TRUE)
root <- normalizePath(args[[1]], winslash = "/", mustWork = TRUE)
lib <- file.path(root, ".r-library")
dir.create(lib, recursive = TRUE, showWarnings = FALSE)
.libPaths(c(lib, .Library))
options(repos = c(CRAN = "https://cloud.r-project.org"))
packages <- c("survey", "mice", "mitools", "jsonlite", "renv")
if (length(args) > 1 && args[[2]] == "restore" && file.exists(file.path(root, "renv.lock"))) {
  if (!requireNamespace("renv", quietly = TRUE)) install.packages("renv", lib = lib)
  renv::restore(project = root, library = lib, prompt = FALSE)
  # renv::restore can consider the host's renv satisfied through .Library.
  # The project requires its own copy, at the version actually in the lock.
  wanted <- renv::lockfile_read(file.path(root, "renv.lock"))$Packages$renv$Version
  local_renv <- find.package("renv", lib.loc = lib, quiet = TRUE)
  if (!length(local_renv) || as.character(packageVersion("renv", lib.loc = lib)) != wanted) {
    host_renv <- find.package("renv", quiet = TRUE)
    if (length(host_renv) && as.character(packageVersion("renv")) == wanted && !length(local_renv)) {
      if (!file.copy(host_renv, lib, recursive = TRUE)) stop("Could not copy matching host renv to project library")
      cat("Copied matching host renv", wanted, "from", host_renv, "to project library\n")
    } else {
      stop("Project renv does not match lock; restore the pinned version separately without changing the lock")
    }
  }
  stopifnot(as.character(packageVersion("renv", lib.loc = lib)) == wanted)
} else {
  missing <- packages[!vapply(packages, requireNamespace, logical(1), quietly = TRUE)]
  if (length(missing)) install.packages(missing, lib = lib, type = if (.Platform$OS.type == "windows") "binary" else "source")
  stopifnot(all(vapply(packages, requireNamespace, logical(1), quietly = TRUE)))
  # Recommended packages ship with this R installation; include their versions
  # when validating the dependency closure, without writing to the system library.
  renv::snapshot(project = root, library = c(lib, .Library), type = "all", prompt = FALSE)
}
cat("R dependencies ready\n")
