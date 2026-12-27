args <- commandArgs(trailingOnly = TRUE)
source(args[[1]], encoding = "UTF-8")
check <- function(x, message) if (!isTRUE(x)) stop(message)
near <- function(a, b) check(abs(a-b) < 1e-10, "Scalar diagnostic mismatch")
cfg <- list(population = list(strata = 3, clusters_per_stratum = 11, cluster_size = 9,
                             sampled_clusters = c(4, 5, 6), cluster_sd = .7))
s <- population_sample(cfg, 7241)
d <- s$data
d$x_original <- d$x
d$x[seq(1, nrow(d), by = 3)] <- NA_real_
supported <- imputation_basis(d, TRUE)
check(supported$diagnostics$support$unsupported_psus_n == 0, "Supported fixture lacks observed values in a PSU")
check(length(supported$diagnostics$aliases_omitted) > 0, "Alias fixture did not exercise nested aliases")
check(supported$diagnostics$rank == supported$diagnostics$requested_rank_all_domain, "Alias removal altered the requested observed predictor space")
mm <- cbind(1, as.matrix(supported$data[, -1, drop = FALSE]))
check(qr(mm[!is.na(supported$data$x), ])$rank == ncol(mm), "Retained basis not full rank")
unsupported <- d
psu <- min(unsupported$psu)
unsupported$x[unsupported$psu == psu] <- NA_real_
failure <- tryCatch(imputation_basis(unsupported, TRUE), error = identity)
check(inherits(failure, "imputation_basis_error"), "All-missing PSU did not fail explicitly")
check(failure$error_code == "unsupported_in_domain_psu", "Support failure code missing")
check(failure$imputation_basis$support$unsupported_psus_n == 1, "Unsupported PSU count wrong")
check(failure$imputation_basis$rank < failure$imputation_basis$requested_rank_all_domain, "Lost support not distinguished from structural aliases")
records <- fit_methods(unsupported, s$truth, TRUE, m = 3, maxit = 2, seed = 1201)
check(length(records) == 5L, "Failed MI dropped a method denominator")
design_record <- records[[which(vapply(records, function(x) x$method == "mi_design", logical(1)))]]
check(design_record$status == "failed", "Unsupported design-aware MI silently succeeded")
check(design_record$error_code == "unsupported_in_domain_psu", "Failed record lost error code")
check(design_record$imputation_basis$support$unsupported_psus_n == 1, "Failed record lost support diagnostics")
simple_record <- records[[which(vapply(records, function(x) x$method == "mi_simple", logical(1)))]]
check(simple_record$status == "ok", "Fixture simple comparator failed unexpectedly")
outside <- unsupported
outside$eligible[outside$psu == psu] <- FALSE
outside_basis <- imputation_basis(outside, TRUE)
check(outside_basis$diagnostics$support$unsupported_psus_n == 0, "PSU wholly outside the domain falsely rejected")
domain_only <- d
domain_only$eligible[domain_only$psu == psu & !is.na(domain_only$x)] <- FALSE
domain_failure <- tryCatch(imputation_basis(domain_only, TRUE), error = identity)
check(inherits(domain_failure, "imputation_basis_error") && domain_failure$error_code == "unsupported_in_domain_psu",
      "Observed x outside the domain incorrectly supplied in-domain PSU support")
all_missing <- d
all_missing$x[] <- NA_real_
all_failure <- tryCatch(imputation_basis(all_missing, TRUE), error = identity)
check(inherits(all_failure, "imputation_basis_error") && all_failure$error_code == "unsupported_in_domain_psu",
      "Entirely missing x did not preserve explicit PSU support failure")
lost_predictor <- s$data
lost_predictor$sex <- rep(c(0, 1, 0), length.out = nrow(lost_predictor))
lost_predictor$x[lost_predictor$sex == 1] <- NA_real_
check(imputation_support(lost_predictor)$unsupported_psus_n == 0, "Lost-sex-level fixture unexpectedly lacks PSU support")
lost_simple <- tryCatch(imputation_basis(lost_predictor, FALSE), error = identity)
lost_design <- tryCatch(imputation_basis(lost_predictor, TRUE), error = identity)
check(inherits(lost_simple, "imputation_basis_error") && lost_simple$error_code == "unsupported_predictor_space",
      "Simple MI silently changed a predictor space lacking observed support")
check(inherits(lost_design, "imputation_basis_error") && lost_design$error_code == "unsupported_predictor_space",
      "Design-aware MI silently changed a predictor space lacking observed support")
fit <- fit_mi(d, TRUE, m = 4, maxit = 2, seed = 8801)
pool <- fit$imputation_diagnostics$pooling
near(pool$within_variance, mean(unlist(pool$completion_variances)))
near(pool$between_variance, var(unlist(pool$completion_estimates)))
near(pool$total_variance, pool$within_variance + (1 + 1/4)*pool$between_variance)
near(pool$total_variance, fit$v)
check(pool$min_complete_df > fit$df && fit$df > 0, "Finite complete/pooled df diagnostics absent")
check(fit$imputation_diagnostics$imputed_x$n == sum(is.na(d$x))*4, "Imputed distribution denominator wrong")
check(fit$imputation_diagnostics$chains$chains == 4 && fit$imputation_diagnostics$chains$iterations == 2,
      "Chain dimensions wrong")
big <- data.frame(stratum = 1, psu = 1:501, x = 1, y = 2, z = 1, sex = 0, eligible = TRUE)
bounded <- imputation_support(big)
check(nrow(bounded$psu_distribution) == 500 && bounded$psu_distribution_omitted == 1,
      "Support storage not bounded or omission count wrong")
evidence <- list(alias_support = supported$diagnostics, unsupported_psu = failure$imputation_basis,
                 records = records, outside_domain = outside_basis$diagnostics$support,
                 domain_only_failure_code = domain_failure$error_code,
                 all_missing_failure_code = all_failure$error_code,
                 lost_predictor_simple = lost_simple$imputation_basis,
                 lost_predictor_design = lost_design$imputation_basis,
                 mi_diagnostics = fit$imputation_diagnostics,
                 bounded_storage = list(retained = nrow(bounded$psu_distribution), omitted = bounded$psu_distribution_omitted))
save_json(evidence, args[[2]])
cat("ALL_SUPPORT_FIXTURES_PASSED\n")
