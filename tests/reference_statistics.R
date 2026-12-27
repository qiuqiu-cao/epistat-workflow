# Independent numerical reference checks: do not use fit_one for reference estimates/variances.
args <- commandArgs(trailingOnly = TRUE)
source(args[[1]], encoding = "UTF-8")
evidence <- list()
check <- function(condition, message) if (!isTRUE(condition)) stop(message)
near <- function(actual, expected, tol = 1e-9) {
  check(all(is.finite(actual)) && all(is.finite(expected)) &&
          max(abs(actual - expected)) <= tol * max(1, max(abs(expected))), "Numerical reference mismatch")
}

cfg <- list(population = list(strata = 3, clusters_per_stratum = 11,
                             cluster_size = 9, sampled_clusters = c(4, 5, 6), cluster_sd = 0.7))
s <- population_sample(cfg, 7241)
d <- s$data
expected_m <- cfg$population$sampled_clusters
check(nrow(d) == 9 * sum(expected_m), "Sample size inconsistent with selected whole PSUs")
for (h in 1:3) {
  part <- d[d$stratum == h, ]
  check(length(unique(part$psu)) == expected_m[[h]], "Wrong PSU count")
  near(part$inclusion_probability, rep(expected_m[[h]] / 11, nrow(part)))
  near(part$weight, rep(11 / expected_m[[h]], nrow(part)))
  check(all(table(part$psu) == 9), "Sampler did not select whole clusters")
}
near(sum(d$weight), s$population_n)
evidence$weights <- list(population_n = s$population_n, sample_n = nrow(d),
                         sum_weights = sum(d$weight), sampled_psus = expected_m,
                         inclusion_probability = expected_m / 11)

# Reconstruct the fixed finite population before any PSU selection. Reference
# coefficient uses an explicit unweighted normal-equation solution, not lm().
set.seed(7241)
stratum <- rep(1:3, each = 11 * 9)
psu <- rep(1:33, each = 9)
cluster <- rnorm(33, sd = 0.7)
age <- rnorm(297)
sex <- rbinom(297, 1, 0.5)
x <- 0.65 * (stratum - 2) + 0.4 * cluster[psu] + 0.3 * age + rnorm(297)
y <- 2 + 0.7 * x + 0.4 * age + 0.2 * sex + 0.25 * (stratum - 2) + cluster[psu] + rnorm(297)
Xpop <- cbind(1, x, age, sex)
truth <- drop(solve(crossprod(Xpop), crossprod(Xpop, y)))[[2]]
near(s$truth, truth)
check(abs(truth - 0.7) > 0.01, "Test population must distinguish finite projection from generating coefficient")
evidence$finite_truth <- list(production = s$truth, reference = truth, generating_coefficient = 0.7)

# One-stage stratified cluster SRS: design linearization covariance calculated
# from centered PSU score totals and the known finite population correction.
manual_fit <- function(dat) {
  domain <- dat$eligible & complete.cases(dat[, c("x", "y", "z", "sex")])
  X <- cbind(1, dat$x, dat$z, dat$sex)
  active <- X[domain, , drop = FALSE]
  w <- dat$weight[domain]
  bread <- solve(crossprod(active, w * active))
  beta <- drop(bread %*% crossprod(active, w * dat$y[domain]))
  score <- matrix(0, nrow(dat), 4)
  score[domain, ] <- active * (w * drop(dat$y[domain] - active %*% beta))
  meat <- matrix(0, 4, 4)
  for (h in sort(unique(dat$stratum))) {
    rows <- which(dat$stratum == h)
    totals <- rowsum(score[rows, , drop = FALSE], dat$psu[rows])
    nh <- nrow(totals)
    centered <- sweep(totals, 2, colMeans(totals), "-")
    correction <- if ("fpc" %in% names(dat)) 1 - nh / unique(dat$fpc[rows]) else 1
    meat <- meat + correction * nh / (nh - 1) * crossprod(centered)
  }
  covariance <- bread %*% meat %*% bread
  # For this fixture every sampled PSU remains represented in the domain.
  df <- nrow(unique(dat[, c("stratum", "psu")])) - length(unique(dat$stratum)) - 3
  list(q = beta[[2]], v = covariance[2, 2], df = df, n = sum(domain))
}
reference <- manual_fit(d)
actual <- fit_one(d)
near(actual$q, reference$q)
near(actual$v, reference$v)
near(actual$df, reference$df)
without_fpc <- d
without_fpc$fpc <- NULL
check(fit_one(without_fpc)$v > actual$v, "Finite correction should reduce this variance")
evidence$design_variance <- list(production_q = actual$q, reference_q = reference$q,
                                production_variance = actual$v, reference_variance = reference$v,
                                finite_design_df = actual$df)

# Preserve the full design before subsetting a domain; independently place zero
# scores outside the domain rather than discarding those observations.
adult <- d
adult$eligible <- adult$z > -0.8 & adult$psu != min(adult$psu)
reference_domain <- manual_fit(adult)
actual_domain <- fit_one(adult)
near(actual_domain$q, reference_domain$q)
near(actual_domain$v, reference_domain$v)
evidence$domain <- list(n = actual_domain$n, production_variance = actual_domain$v,
                       reference_variance = reference_domain$v,
                       zero_domain_psu_preserved = TRUE)

missing <- amputate(d, "MAR", 0.3, 921)$data
missing$x_original <- d$x
basis <- imputation_basis(missing, TRUE)
observed <- !is.na(basis$data$x)
retained <- cbind(1, as.matrix(basis$data[, -1, drop = FALSE]))
pred <- missing[, c("y", "z", "sex")]
pred$stratum <- factor(missing$stratum)
pred$psu <- factor(interaction(missing$stratum, missing$psu, drop = TRUE))
pred$log_weight <- log(missing$weight)
requested <- model.matrix(~., pred)
rank_reference <- qr(requested[observed, ], tol = 1e-9)$rank
check(qr(retained[observed, ], tol = 1e-9)$rank == ncol(retained), "Observed-case imputation basis is rank deficient")
check(ncol(retained) == rank_reference, "Requested predictor column space was lost")
near(max(abs(qr.resid(qr(retained[observed, ]), requested[observed, ]))), 0, 1e-8)
check(length(basis$diagnostics$aliases_omitted) > 0, "Fixture must contain nested design aliases")

# Repeat the imputation draw with a fixed seed, then independently estimate each
# completion and pool estimates/design variances using mitools' documented
# finite complete-data df formula (not MIcombine()).
methods <- rep("", ncol(basis$data)); names(methods) <- names(basis$data); methods[["x"]] <- "norm"
pm <- matrix(0, ncol(basis$data), ncol(basis$data), dimnames = list(names(basis$data), names(basis$data)))
pm["x", setdiff(names(basis$data), "x")] <- 1
imp <- mice(basis$data, m = 4, maxit = 2, method = methods, predictorMatrix = pm,
            seed = 8801, printFlag = FALSE, remove.collinear = FALSE, remove.constant = FALSE)
check(is.null(imp$loggedEvents) || !any(grepl("ridge", as.character(imp$loggedEvents$out), ignore.case = TRUE)),
      "Full-rank fixture unexpectedly required ridge fallback")
manual_completions <- lapply(1:4, function(i) {
  completed <- missing
  completed$x[basis$idx] <- complete(imp, i)$x
  manual_fit(completed)
})
q <- vapply(manual_completions, function(f) f$q, numeric(1))
u <- vapply(manual_completions, function(f) f$v, numeric(1))
qbar <- mean(q); ubar <- mean(u); B <- var(q); T <- ubar + (1 + 1/4) * B
r <- (1 + 1/4) * B / ubar
old_df <- (4 - 1) * (1 + 1/r)^2
complete_df <- min(vapply(manual_completions, function(f) f$df, numeric(1)))
observed_df <- ((complete_df + 1)/(complete_df + 3)) * complete_df * ubar/(ubar + B)
pooled_df <- 1/(1/old_df + 1/observed_df)
pooled <- fit_mi(missing, TRUE, 4, 2, 8801)
near(pooled$q, qbar); near(pooled$v, T); near(pooled$df, pooled_df)
check(is.finite(pooled$df) && pooled$df > 0 && pooled$df < complete_df,
      "MI must retain the finite survey degrees of freedom")
check(is.finite(pooled$v) && pooled$v > 0, "MI variance must be finite positive")
check(length(pooled$imputation_events) == 0 || !any(grepl("ridge", as.character(pooled$imputation_events$out), ignore.case = TRUE)),
      "Production MI unexpectedly required ridge fallback")
evidence$mi <- list(q = pooled$q, reference_q = qbar, variance = pooled$v, reference_variance = T,
                    df = pooled$df, reference_df = pooled_df, complete_df = complete_df,
                    basis_rank = basis$diagnostics$rank, aliases_omitted = basis$diagnostics$aliases_omitted,
                    observed_n = basis$diagnostics$observed_n, hidden_ridge = FALSE)

records <- fit_methods(missing, s$truth, TRUE, m = 3, maxit = 1, seed = 1201, confidence = 0.95)
ref_record <- records[[which(vapply(records, function(x) x$method == "complete_reference", logical(1)))]]
check(ref_record$status == "ok", "Reference fit failed")
near(ref_record$lower, reference$q - qt(0.975, reference$df) * sqrt(reference$v))
near(ref_record$upper, reference$q + qt(0.975, reference$df) * sqrt(reference$v))
check(qt(0.975, reference$df) > qnorm(0.975), "Finite-design CI should be wider than normal CI")
evidence$interval <- list(lower = ref_record$lower, upper = ref_record$upper,
                          critical_t = qt(0.975, reference$df), critical_normal = qnorm(0.975))

# Determinism: exact data/estimator output equality; elapsed time is not an
# inferential output and is deliberately excluded.
check(identical(population_sample(cfg, 7241), population_sample(cfg, 7241)), "Population/sample seed is not repeatable")
check(identical(amputate(d, "MAR", 0.3, 921), amputate(d, "MAR", 0.3, 921)), "Missingness seed is not repeatable")
pooled_repeat <- fit_mi(missing, TRUE, 4, 2, 8801)
check(identical(pooled, pooled_repeat), "MI is not exactly reproducible for fixed seed")
evidence$reproducibility <- list(population_exact = TRUE, missingness_exact = TRUE, mi_exact = TRUE)

# Checkpoint recovery starts at the unfinished replicate and leaves previously
# completed files byte-for-byte unchanged. Compare against a fresh run.
work <- args[[3]]
cfg$seed <- 2137; cfg$confidence <- 0.95
cfg$missingness <- list(mechanisms = "MCAR", rates = 0.3)
cfg$profiles <- list(test = list(repetitions = 1, imputations = 3, iterations = 1))
job <- list(operation = "simulate", config = cfg, profile = "test", checkpoint_dir = file.path(work, "resume"))
main(job)
first_path <- file.path(job$checkpoint_dir, "MCAR_30_r0001.json")
before <- readBin(first_path, "raw", n = file.info(first_path)$size)
job$config$profiles$test$repetitions <- 2
main(job)
after <- readBin(first_path, "raw", n = file.info(first_path)$size)
check(identical(before, after), "Resume overwrote completed checkpoint")
fresh <- job; fresh$checkpoint_dir <- file.path(work, "fresh")
main(fresh)
strip_timing <- function(file) {
  value <- fromJSON(file, simplifyVector = FALSE)
  value$records <- lapply(value$records, function(record) { record$elapsed_seconds <- NULL; record })
  value
}
for (i in 1:2) {
  name <- sprintf("MCAR_30_r%04d.json", i)
  check(identical(strip_timing(file.path(job$checkpoint_dir, name)),
                  strip_timing(file.path(fresh$checkpoint_dir, name))), "Fresh and resumed inferential output differ")
}
evidence$checkpoint_resume <- list(completed_unchanged = TRUE, fresh_numerical_output_equal = TRUE, repetitions = 2)
save_json(evidence, args[[2]])
cat("ALL_INDEPENDENT_REFERENCES_PASSED\n")
