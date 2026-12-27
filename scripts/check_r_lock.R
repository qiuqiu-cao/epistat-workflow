# Compare installed package DESCRIPTION versions with the retained renv lock.
# Recommended packages may come from the R installation; project packages
# should be available from .r-library. This check does not hash binary contents.
args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 2) stop("Usage: Rscript --vanilla scripts/check_r_lock.R ROOT OUTPUT_JSON")
root <- normalizePath(args[[1]], winslash = "/", mustWork = TRUE)
lib <- file.path(root, ".r-library")
.libPaths(c(lib, .Library))
if (!requireNamespace("jsonlite", quietly = TRUE)) stop("jsonlite not available")
lock <- jsonlite::fromJSON(file.path(root, "renv.lock"), simplifyVector = FALSE)
rows <- lapply(names(lock$Packages), function(n) {
  path <- find.package(n, quiet = TRUE)
  list(name = n, expected = lock$Packages[[n]]$Version,
       actual = if (length(path)) packageDescription(n, fields = "Version") else NA_character_,
       path = if (length(path)) path else NA_character_)
})
bad <- vapply(rows, function(x) is.na(x$actual) || x$expected != x$actual, logical(1))
result <- list(R_expected = lock$R$Version, R_actual = as.character(getRversion()),
               package_count = length(rows), mismatch_count = sum(bad), packages = rows,
               scope = "Package version strings and paths only; binary provenance not verified")
jsonlite::write_json(result, args[[2]], auto_unbox = TRUE, pretty = TRUE, na = "null")
if (any(bad) || result$R_expected != result$R_actual) quit(status = 1)
