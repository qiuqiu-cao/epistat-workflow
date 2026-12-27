# Independent R reference evaluator for Stage 5 unseen epidemiological families:
#   1. survival_cohort        (right-censored Cox proportional hazards via survival::coxph)
#   2. matched_case_control   (1:m conditional logistic regression via survival::clogit)
#   3. interrupted_time_series (segmented linear regression via stats::lm with finite-df t CI)
#
# Usage:
#   Rscript --vanilla reference_unseen.R <family> <data_csv> <out_json>

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 3L) {
  stop("Usage: reference_unseen.R <family> <data_csv> <out_json>")
}
family <- args[[1L]]
data_csv <- args[[2L]]
out_json <- args[[3L]]

suppressPackageStartupMessages({
  library(survival)
})

# Minimal pure-R JSON serializer so this reference never depends on candidate helpers
json_escape <- function(x) {
  x <- gsub("\\\\", "\\\\\\\\", x)
  x <- gsub("\"", "\\\\\"", x)
  x <- gsub("\n", "\\\\n", x)
  paste0("\"", x, "\"")
}

to_json <- function(x) {
  if (is.null(x)) return("null")
  if (is.list(x)) {
    nms <- names(x)
    if (is.null(nms)) {
      return(paste0("[", paste(vapply(x, to_json, character(1L)), collapse = ","), "]"))
    }
    pairs <- vapply(seq_along(x), function(i) {
      paste0(json_escape(nms[[i]]), ":", to_json(x[[i]]))
    }, character(1L))
    return(paste0("{", paste(pairs, collapse = ","), "}"))
  }
  if (length(x) > 1L) {
    return(paste0("[", paste(vapply(as.list(x), to_json, character(1L)), collapse = ","), "]"))
  }
  if (is.logical(x)) return(if (is.na(x)) "null" else if (x) "true" else "false")
  if (is.numeric(x)) {
    if (is.na(x) || !is.finite(x)) return("null")
    if (is.integer(x)) return(as.character(x))
    return(sprintf("%.12g", x))
  }
  json_escape(as.character(x))
}

df <- read.csv(data_csv, stringsAsFactors = FALSE)

if (family == "survival_cohort") {
  # Required columns: id, time, event, exposure, age
  ok <- !is.na(df$time) & !is.na(df$event) & !is.na(df$exposure) & !is.na(df$age) & (df$time > 0)
  sub <- df[ok, , drop = FALSE]
  fit <- coxph(Surv(time, event) ~ exposure + age, data = sub, ties = "efron")
  sm <- summary(fit)
  beta <- unname(coef(fit)[["exposure"]])
  se <- unname(sm$coefficients["exposure", "se(coef)"])
  zcrit <- qnorm(0.975)
  res <- list(
    family = family,
    engine = "independent_r_survival_coxph",
    n_total = as.integer(nrow(sub)),
    n_events = as.integer(sum(sub$event == 1)),
    n_censored = as.integer(sum(sub$event == 0)),
    total_person_time = as.numeric(sum(sub$time)),
    estimate_log = as.numeric(beta),
    estimate = as.numeric(exp(beta)),
    se_log = as.numeric(se),
    ci_low = as.numeric(exp(beta - zcrit * se)),
    ci_high = as.numeric(exp(beta + zcrit * se)),
    p_value = as.numeric(sm$coefficients["exposure", "Pr(>|z|)"]),
    member_ids = as.character(sort(sub$id))
  )
} else if (family == "matched_case_control") {
  # Required columns: id, match_set, case, exposure, age
  ok <- !is.na(df$match_set) & !is.na(df$case) & !is.na(df$exposure) & !is.na(df$age)
  sub <- df[ok, , drop = FALSE]
  # Retain only complete matched sets having at least 1 case and 1 control
  set_cases <- tapply(sub$case == 1, sub$match_set, sum)
  set_ctrls <- tapply(sub$case == 0, sub$match_set, sum)
  valid_sets <- names(set_cases)[set_cases >= 1 & set_ctrls >= 1]
  sub <- sub[as.character(sub$match_set) %in% valid_sets, , drop = FALSE]
  fit <- clogit(case ~ exposure + age + strata(match_set), data = sub)
  sm <- summary(fit)
  beta <- unname(coef(fit)[["exposure"]])
  se <- unname(sm$coefficients["exposure", "se(coef)"])
  zcrit <- qnorm(0.975)
  res <- list(
    family = family,
    engine = "independent_r_survival_clogit",
    n_total = as.integer(nrow(sub)),
    n_complete_sets = as.integer(length(valid_sets)),
    n_cases = as.integer(sum(sub$case == 1)),
    n_controls = as.integer(sum(sub$case == 0)),
    estimate_log = as.numeric(beta),
    estimate = as.numeric(exp(beta)),
    se_log = as.numeric(se),
    ci_low = as.numeric(exp(beta - zcrit * se)),
    ci_high = as.numeric(exp(beta + zcrit * se)),
    p_value = as.numeric(sm$coefficients["exposure", "Pr(>|z|)"]),
    member_ids = as.character(sort(sub$id))
  )
} else if (family == "interrupted_time_series") {
  # Required columns: period, time_idx, intervention, time_after, rate
  ok <- !is.na(df$time_idx) & !is.na(df$intervention) & !is.na(df$time_after) & !is.na(df$rate)
  sub <- df[ok, , drop = FALSE]
  fit <- lm(rate ~ time_idx + intervention + time_after, data = sub)
  sm <- summary(fit)
  df_res <- as.integer(df.residual(fit))
  tcrit <- qt(0.975, df = df_res)
  b_lvl <- unname(coef(fit)[["intervention"]])
  se_lvl <- unname(sm$coefficients["intervention", "Std. Error"])
  b_slp <- unname(coef(fit)[["time_after"]])
  se_slp <- unname(sm$coefficients["time_after", "Std. Error"])
  res <- list(
    family = family,
    engine = "independent_r_stats_its_lm",
    n_total = as.integer(nrow(sub)),
    n_pre = as.integer(sum(sub$intervention == 0)),
    n_post = as.integer(sum(sub$intervention == 1)),
    df = df_res,
    estimate = as.numeric(b_lvl),
    se = as.numeric(se_lvl),
    ci_low = as.numeric(b_lvl - tcrit * se_lvl),
    ci_high = as.numeric(b_lvl + tcrit * se_lvl),
    p_value = as.numeric(sm$coefficients["intervention", "Pr(>|t|)"]),
    slope_change = as.numeric(b_slp),
    se_slope = as.numeric(se_slp),
    ci_low_slope = as.numeric(b_slp - tcrit * se_slp),
    ci_high_slope = as.numeric(b_slp + tcrit * se_slp),
    member_ids = as.character(sort(sub$period))
  )
} else {
  stop(paste("Unsupported unseen family:", family))
}

writeLines(to_json(res), con = out_json, useBytes = TRUE)
