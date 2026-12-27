args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 3L) {
  stop("Usage: Rscript --vanilla analyze.R DATA.csv SPEC.json RESULT.json")
}

spec <- jsonlite::read_json(args[[2]], simplifyVector = TRUE)
raw <- utils::read.csv(
  args[[1]], na.strings = "", check.names = FALSE, colClasses = "character"
)
if (!nrow(raw) || anyDuplicated(names(raw))) {
  stop("Expected a nonempty design frame with unique column names.")
}

column <- function(name, identifier = FALSE) {
  if (!is.character(name) || length(name) != 1L || is.na(name) ||
      !nzchar(name) || !name %in% names(raw)) {
    stop("A required column is absent or unspecified.")
  }
  values <- raw[[name]]
  if (identifier) {
    if (anyNA(values) || any(!nzchar(trimws(values)))) {
      stop("Missing or blank design identifier in column: ", name)
    }
    return(values)
  }
  numeric_values <- suppressWarnings(as.numeric(values))
  if (any(!is.na(values) & !is.finite(numeric_values))) {
    stop("Invalid or non-finite numeric value in column: ", name)
  }
  numeric_values
}

design_spec <- spec$design
frame <- data.frame(
  stratum = column(design_spec$stratum, identifier = TRUE),
  psu = column(design_spec$psu, identifier = TRUE),
  weight = column(design_spec$weight),
  domain = column(spec$domain),
  outcome = column(spec$outcome)
)
if (anyNA(frame$weight) || any(frame$weight <= 0)) {
  stop("Design weights must be finite and strictly positive.")
}
if (!all(frame$domain %in% c(0, 1))) stop("Expected a numeric 0/1 domain.")
if (identical(spec$unit, "proportion") &&
    !all(frame$outcome[!is.na(frame$outcome)] %in% c(0, 1))) {
  stop("Expected 0/1 observed outcomes for a proportion.")
}

fpc <- NULL
if (!is.null(design_spec$fpc)) {
  frame$fpc <- column(design_spec$fpc)
  if (anyNA(frame$fpc) || any(frame$fpc < 1 | frame$fpc != floor(frame$fpc))) {
    stop("The FPC must be a positive integer population PSU count.")
  }
  for (idx in split(seq_len(nrow(frame)), frame$stratum)) {
    counts <- unique(frame$fpc[idx])
    if (length(counts) != 1L || counts < length(unique(frame$psu[idx]))) {
      stop("The FPC must be constant within a stratum and cover all sampled PSUs.")
    }
  }
  fpc <- ~fpc
}

full_design <- survey::svydesign(
  ids = ~psu, strata = ~stratum, weights = ~weight, fpc = fpc,
  nest = TRUE, data = frame
)
observed_design <- subset(full_design, domain == 1 & !is.na(outcome))
observed <- observed_design$variables
if (!nrow(observed)) stop("No observed outcomes in the domain.")
n_contributing_strata <- length(unique(observed$stratum))
count_psu <- function(rows) nrow(unique(rows[c("stratum", "psu")]))
n_contributing_psu <- count_psu(observed)
df <- n_contributing_psu - n_contributing_strata
if (df <= 0) stop("Insufficient contributing design degrees of freedom.")

mean_stat <- survey::svymean(~outcome, observed_design)
estimate <- unname(stats::coef(mean_stat)[1])
se <- unname(survey::SE(mean_stat)[1])
margin <- stats::qt(0.975, df) * se
n_domain <- sum(frame$domain == 1)
result <- list(
  n_design = nrow(frame),
  n_domain = n_domain,
  n_observed = nrow(observed),
  n_missing = n_domain - nrow(observed),
  n_strata = length(unique(frame$stratum)),
  n_psu = count_psu(frame),
  n_contributing_strata = n_contributing_strata,
  n_contributing_psu = n_contributing_psu,
  sum_w_observed = sum(observed$weight),
  estimate = estimate, se = se, df = df,
  ci_low = estimate - margin, ci_high = estimate + margin
)
if (!all(is.finite(unlist(result, use.names = FALSE)))) {
  stop("The design calculation yielded a non-finite result.")
}
jsonlite::write_json(result, args[[3]], auto_unbox = TRUE, pretty = TRUE, digits = NA)
