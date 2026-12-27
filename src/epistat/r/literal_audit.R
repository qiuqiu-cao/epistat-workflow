# Parse only. Never source or evaluate the submitted program in this check.
expressions <- parse(file = commandArgs(TRUE)[[1L]], keep.source = FALSE, encoding = "UTF-8")
known <- character()
effect <- function(name) {
  grepl("(^|[._])(estimate|cif|hr|rr|or|coef|risk|rate|effect|beta|auc)$",
        name, ignore.case = TRUE)
}
operation <- function(x) {
  if (is.call(x) && is.symbol(x[[1L]])) as.character(x[[1L]]) else ""
}
constant <- function(x) {
  if (missing(x)) return(FALSE)
  if (is.numeric(x)) return(TRUE)
  if (is.symbol(x)) return(as.character(x) %in% known)
  if (is.character(x)) return(is.finite(suppressWarnings(as.numeric(x))))
  if (!operation(x) %in% c("(", "+", "-", "*", "/", "^", "as.numeric", "as.double",
                            "as.integer", "c", "round", "exp", "log", "sqrt")) return(FALSE)
  length(x) > 1L && all(vapply(as.list(x)[-1L], constant, logical(1)))
}
target <- function(x) {
  if (is.symbol(x)) return(as.character(x))
  if (operation(x) %in% c("$", "[[") && length(x) == 3L &&
      (is.symbol(x[[3L]]) || is.character(x[[3L]]))) return(as.character(x[[3L]]))
  ""
}
inspect <- function(x, top = FALSE) {
  if (missing(x)) return(FALSE)
  # Parsed character values have already had their R escapes decoded, independently of quote style.
  if (is.character(x)) {
    key <- '"(?:[[:alnum:]_.]+[._])?(?:estimate|cif|hr|rr|or|coef|risk|rate|effect|beta|auc)"'
    value <- '\\s*:\\s*"?[-+]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:e[-+]?[0-9]+)?"?\\s*(?=[,}]|$)'
    return(any(grepl(paste0(key, value), x, perl = TRUE, ignore.case = TRUE)))
  }
  if (!is.call(x)) return(FALSE)
  op <- operation(x)
  if (op %in% c("<-", "=", "<<-")) {
    name <- target(x[[2L]])
    fixed <- constant(x[[3L]])
    if (fixed && effect(name)) return(TRUE)
    if (top && is.symbol(x[[2L]])) {
      known <<- if (fixed) union(known, name) else setdiff(known, name)
    }
  }
  arguments <- as.list(x)[-1L]
  labels <- names(arguments)
  for (i in seq_along(arguments)) {
    if (!is.null(labels) && effect(labels[[i]]) && constant(arguments[[i]])) return(TRUE)
    if (inspect(arguments[[i]], top = top && op == "{")) return(TRUE)
  }
  FALSE
}
flag <- any(vapply(expressions, inspect, logical(1), top = TRUE))
cat(if (flag) "LITERAL" else "NO_LITERAL")
