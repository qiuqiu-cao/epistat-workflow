# Usage: Rscript --vanilla reference.R DATA.csv SPEC.json OUT.json
# Only JSON parsing and serialization use jsonlite. Statistical calculations use base R.
args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) == 3L)
dat <- read.csv(args[1], na.strings = c("", "NA"), stringsAsFactors = FALSE,
                check.names = FALSE)
spec <- jsonlite::fromJSON(args[2], simplifyVector = FALSE)
design <- spec$design
fields <- c(design$stratum, design$psu, design$weight, design$fpc, spec$domain, spec$outcome)
stopifnot(all(fields %in% names(dat)))
stratum <- dat[[design$stratum]]
psu <- dat[[design$psu]]
weight <- dat[[design$weight]]
domain <- dat[[spec$domain]]
value <- dat[[spec$outcome]]
stopifnot(!anyNA(stratum), !anyNA(psu), all(is.finite(weight) & weight > 0),
          !anyNA(domain), all(domain %in% c(0, 1)), is.numeric(value))
in_domain <- domain == 1
observed <- in_domain & !is.na(value)
stopifnot(any(observed), all(is.finite(value[observed])))
den <- sum(weight[observed])
estimate <- sum(weight[observed] * value[observed]) / den

# Expanded to the full set of frame rows, so empty clusters remain in the variance.
row_score <- numeric(nrow(dat))
row_score[observed] <- weight[observed] * (value[observed] - estimate) / den
strata <- split(seq_len(nrow(dat)), stratum)
stratum_stats <- lapply(strata, function(rows) {
  units <- split(rows, psu[rows])
  m <- length(units)
  stopifnot(m >= 2L)
  z <- vapply(units, function(ids) sum(row_score[ids]), numeric(1))
  present <- vapply(units, function(ids) any(observed[ids]), logical(1))
  correction <- 1
  if (!is.null(design$fpc)) {
    N <- unique(dat[[design$fpc]][rows])
    stopifnot(length(N) == 1L, is.finite(N), N >= m, N == floor(N))
    correction <- 1 - m / N
  }
  variance <- correction * m / (m - 1) * sum((z - mean(z))^2)
  c(m = m, contributing = sum(present), variance = variance)
})
m <- vapply(stratum_stats, "[[", numeric(1), "m")
contributing <- vapply(stratum_stats, "[[", numeric(1), "contributing")
variance <- sum(vapply(stratum_stats, "[[", numeric(1), "variance"))
se <- sqrt(variance)
df <- sum(contributing) - sum(contributing > 0)
stopifnot(df > 0L, is.finite(se))
margin <- qt(0.975, df) * se

ans <- list(n_design = nrow(dat), n_domain = sum(in_domain),
            n_observed = sum(observed), n_missing = sum(in_domain & is.na(value)),
            n_strata = length(strata), n_psu = sum(m),
            n_contributing_strata = sum(contributing > 0), n_contributing_psu = sum(contributing),
            sum_w_observed = den, estimate = estimate, se = se, df = df,
            ci_low = estimate - margin, ci_high = estimate + margin)
jsonlite::write_json(ans, args[3], auto_unbox = TRUE, digits = NA, pretty = TRUE)
