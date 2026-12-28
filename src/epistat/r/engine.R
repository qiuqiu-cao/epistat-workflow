.libPaths(c(Sys.getenv("R_LIBS_USER"), .libPaths()))
suppressPackageStartupMessages({library(survey); library(mice); library(mitools); library(jsonlite)})
options(survey.lonely.psu = "fail")

save_json <- function(object, path) {
  temp <- paste0(path, ".tmp")
  jsonlite::write_json(object, temp, auto_unbox = TRUE, pretty = TRUE, digits = 16, na = "null", null = "null")
  if (file.exists(path)) unlink(path)
  stopifnot(file.rename(temp, path))
}

population_sample <- function(cfg, seed) {
  set.seed(seed)
  p <- cfg$population
  H <- p$strata; C <- p$clusters_per_stratum; K <- p$cluster_size
  stratum <- rep(seq_len(H), each = C * K)
  psu <- rep(seq_len(H * C), each = K)
  u <- rnorm(H * C, sd = p$cluster_sd)
  z <- rnorm(length(psu)); sex <- rbinom(length(psu), 1, 0.5)
  x <- 0.65 * (stratum - (H + 1)/2) + 0.4 * u[psu] + 0.3 * z + rnorm(length(psu))
  y <- 2 + 0.7 * x + 0.4 * z + 0.2 * sex + 0.25 * (stratum - (H + 1)/2) + u[psu] + rnorm(length(psu))
  pop <- data.frame(x, y, z, sex, stratum, psu)
  # Finite-population projection, deliberately distinct from structural coefficient 0.7.
  truth <- unname(coef(lm(y ~ x + z + sex, data = pop))[["x"]])
  selected <- unlist(lapply(seq_len(H), function(h) sample(((h-1)*C+1):(h*C), p$sampled_clusters[[h]])))
  dat <- pop[pop$psu %in% selected, ]
  dat$inclusion_probability <- unlist(p$sampled_clusters)[dat$stratum]/C
  dat$weight <- 1/dat$inclusion_probability
  dat$fpc <- C; dat$eligible <- TRUE
  list(data = dat, truth = truth, population_n = nrow(pop))
}

amputate <- function(dat, mechanism, rate, seed) {
  set.seed(seed)
  score <- switch(mechanism, MCAR = rep(0, nrow(dat)),
                  MAR = 0.7 * as.numeric(scale(dat$z)) + 0.5 * as.numeric(scale(dat$y)),
                  MNAR = 0.9 * as.numeric(scale(dat$x)), stop("Unknown mechanism"))
  intercept <- uniroot(function(a) mean(plogis(a + score)) - rate, c(-30, 30))$root
  missing <- runif(nrow(dat)) < plogis(intercept + score)
  dat$x[missing] <- NA_real_
  list(data = dat, fraction = mean(missing))
}

make_design <- function(dat) {
  stopifnot(all(is.finite(dat$weight)), all(dat$weight > 0), !anyNA(dat$stratum), !anyNA(dat$psu))
  if ("fpc" %in% names(dat)) {
    svydesign(ids = ~psu, strata = ~stratum, weights = ~weight, fpc = ~fpc, data = dat, nest = TRUE)
  } else {
    svydesign(ids = ~psu, strata = ~stratum, weights = ~weight, data = dat, nest = TRUE)
  }
}

fit_one <- function(dat, complete_case = FALSE) {
  des <- make_design(dat)
  domain <- dat$eligible & !is.na(dat$y) & !is.na(dat$z) & !is.na(dat$sex)
  if (complete_case) domain <- domain & !is.na(dat$x)
  des <- subset(des, domain)
  fit <- svyglm(y ~ x + z + sex, design = des)
  q <- unname(coef(fit)[["x"]]); v <- unname(vcov(fit)["x", "x"])
  df <- fit$df.residual
  if (!is.finite(q) || !is.finite(v) || v <= 0 || df <= 0) stop("Non-estimable coefficient/variance/df")
  list(q = q, v = v, df = df, n = nrow(des$variables))
}

imputation_domain <- function(dat) {
  !is.na(dat$eligible) & dat$eligible & !is.na(dat$y) & !is.na(dat$z) & !is.na(dat$sex)
}

numeric_diagnostics <- function(x) {
  x <- as.numeric(x)
  finite <- x[is.finite(x)]
  if (!length(finite)) return(list(n = length(x), finite_n = 0L, nonfinite_n = length(x)))
  list(n = length(x), finite_n = length(finite), nonfinite_n = sum(!is.finite(x)),
       mean = mean(finite), sd = if(length(finite) > 1) sd(finite) else NA_real_,
       min = min(finite), q01 = unname(quantile(finite, .01)),
       q25 = unname(quantile(finite, .25)), median = median(finite),
       q75 = unname(quantile(finite, .75)), q99 = unname(quantile(finite, .99)), max = max(finite))
}

imputation_support <- function(dat, cap = 500L) {
  domain <- imputation_domain(dat)
  active <- dat[domain, c("stratum", "psu", "x"), drop = FALSE]
  if (!nrow(active)) stop("Empty imputation domain")
  groups <- split(seq_len(nrow(active)), interaction(active$stratum, active$psu, drop = TRUE))
  support <- do.call(rbind, lapply(groups, function(i) {
    data.frame(stratum = as.character(active$stratum[i[1]]), psu = as.character(active$psu[i[1]]),
               domain_n = length(i), observed_x_n = sum(!is.na(active$x[i])),
               missing_x_n = sum(is.na(active$x[i])), stringsAsFactors = FALSE)
  }))
  rownames(support) <- NULL
  unsupported <- support[support$observed_x_n == 0L, , drop = FALSE]
  list(domain_n = nrow(active), in_domain_psus = nrow(support),
       unsupported_psus_n = nrow(unsupported),
       per_psu_observed_x = numeric_diagnostics(support$observed_x_n),
       psu_distribution = head(support, cap), psu_distribution_total = nrow(support),
       psu_distribution_omitted = max(0L, nrow(support) - cap),
       unsupported_psus = head(unsupported, cap), unsupported_psus_omitted = max(0L, nrow(unsupported) - cap),
       storage_cap_psus = cap,
       interpretation = "Support is assessed within the analysis domain, separately for each sampled stratum-PSU")
}

stop_basis <- function(message, diagnostics, code) {
  stop(structure(list(message = message, call = NULL, imputation_basis = diagnostics, error_code = code),
                 class = c("imputation_basis_error", "error", "condition")))
}

imputation_basis <- function(dat, design_aware) {
  domain <- imputation_domain(dat)
  idx <- which(domain)
  support <- imputation_support(dat)
  predictors <- dat[idx, c("y", "z", "sex"), drop = FALSE]
  if (design_aware) {
    predictors$stratum <- factor(dat$stratum[idx])
    predictors$psu <- factor(interaction(dat$stratum[idx], dat$psu[idx], drop = TRUE))
    predictors$log_weight <- log(dat$weight[idx])
  }
  mm <- model.matrix(~., data = predictors)
  observed <- !is.na(dat$x[idx])
  # Full and observed ranks distinguish structural aliases from lost support.
  # No predictor basis reduction may replace an unsupported PSU effect.
  qr_obs <- qr(mm[observed, , drop = FALSE], tol = 1e-9)
  qr_all <- qr(mm, tol = 1e-9)
  keep <- sort(qr_obs$pivot[seq_len(qr_obs$rank)])
  retained <- colnames(mm)[keep]
  omitted <- setdiff(colnames(mm), retained)
  diagnostics <- list(rank = qr_obs$rank, requested_rank_all_domain = qr_all$rank,
                      requested_columns = ncol(mm), observed_n = sum(observed),
                      retained = as.list(retained), aliases_omitted = as.list(omitted),
                      support = support, design_aware = design_aware,
                      interpretation = "Full-rank basis of the requested joint predictor space on observed cases")
  if (design_aware && support$unsupported_psus_n > 0L) {
    stop_basis(paste0("Unsupported design-aware imputation: ", support$unsupported_psus_n,
                     " in-domain sampled PSU(s) have all x missing; no fallback is permitted"),
               diagnostics, "unsupported_in_domain_psu")
  }
  if (qr_all$rank > qr_obs$rank) {
    stop_basis("Unsupported imputation predictor space: observed rows do not span the requested domain predictor space; no fallback is permitted",
               diagnostics, "unsupported_predictor_space")
  }
  if (sum(observed) <= length(keep) + 2) {
    stop_basis("Insufficient observed cases for the imputation basis", diagnostics, "insufficient_observed_support")
  }
  columns <- setdiff(keep, which(colnames(mm) == "(Intercept)"))
  imp_data <- data.frame(x = dat$x[idx], mm[, columns, drop = FALSE], check.names = TRUE)
  list(data = imp_data, idx = idx, diagnostics = diagnostics)
}

mi_diagnostics <- function(imp, basis, fits, combined, m, maxit, cap = 50L) {
  q <- vapply(fits, function(f) f$q, numeric(1))
  u <- vapply(fits, function(f) f$v, numeric(1))
  complete_df <- min(vapply(fits, function(f) f$df, numeric(1)))
  draws <- as.matrix(imp$imp$x)
  per_completion <- lapply(seq_len(min(m, cap)), function(i) c(list(completion = i), numeric_diagnostics(draws[, i])))
  chain_mean <- imp$chainMean["x", , , drop = FALSE]
  chain_var <- imp$chainVar["x", , , drop = FALSE]
  # Store bounded summaries, not participant-level draws or unbounded chains.
  last_mean <- as.numeric(chain_mean[1, maxit, ])
  last_var <- as.numeric(chain_var[1, maxit, ])
  list(pooling = list(imputations = m, within_variance = mean(u), between_variance = var(q),
                      total_variance = unname(combined$variance[1, 1]),
                      total_formula = mean(u) + (1 + 1/m) * var(q), min_complete_df = complete_df,
                      pooled_df = unname(combined$df[[1]]),
                      missing_information = unname(combined$missinfo[[1]]),
                      completion_estimates = as.list(head(q, cap)), completion_variances = as.list(head(u, cap)),
                      completions_omitted = max(0L, m - cap)),
       observed_x = numeric_diagnostics(basis$data$x[!is.na(basis$data$x)]),
       imputed_x = numeric_diagnostics(draws),
       imputed_by_completion = per_completion,
       imputed_completions_omitted = max(0L, m - cap),
       chains = list(iterations = maxit, chains = m, chain_mean = numeric_diagnostics(chain_mean),
                     chain_variance = numeric_diagnostics(chain_var),
                     last_iteration_mean = as.list(head(last_mean, cap)),
                     last_iteration_variance = as.list(head(last_var, cap)),
                     chain_details_omitted = max(0L, m - cap),
                     first_to_last_mean_change = numeric_diagnostics(last_mean - as.numeric(chain_mean[1, 1, ]))),
       storage_cap_completions = cap,
       interpretation = "Descriptive chain and draw diagnostics; these summaries do not certify convergence or MAR")
}

fit_mi <- function(dat, design_aware, m, maxit, seed) {
  if (m < 2L || maxit < 1L) stop("MI requires at least two imputations and one iteration")
  basis <- imputation_basis(dat, design_aware)
  imp_data <- basis$data; idx <- basis$idx
  methods <- rep("", ncol(imp_data)); names(methods) <- names(imp_data); methods[["x"]] <- "norm"
  pred <- matrix(0, ncol(imp_data), ncol(imp_data), dimnames = list(names(imp_data), names(imp_data)))
  pred["x", setdiff(names(imp_data), "x")] <- 1
  imp <- mice(imp_data, m = m, maxit = maxit, method = methods, predictorMatrix = pred,
              seed = seed, printFlag = FALSE, remove.collinear = FALSE, remove.constant = FALSE)
  fits <- lapply(seq_len(m), function(i) {
    d <- dat; d$x[idx] <- complete(imp, i)$x; fit_one(d)
  })
  combined <- MIcombine(lapply(fits, function(f) c(x = f$q)),
                        lapply(fits, function(f) matrix(f$v, 1, 1, dimnames = list("x", "x"))),
                        df.complete = min(vapply(fits, function(f) f$df, numeric(1))))
  event_total <- if (is.null(imp$loggedEvents)) 0L else nrow(imp$loggedEvents)
  events <- if (is.null(imp$loggedEvents)) list() else head(imp$loggedEvents, 100L)
  diagnostics <- mi_diagnostics(imp, basis, fits, combined, m, maxit)
  diagnostics$events <- list(total = event_total, retained = min(event_total, 100L), omitted = max(0L, event_total - 100L))
  list(q = unname(combined$coefficients[["x"]]), v = unname(combined$variance[1,1]),
       df = unname(combined$df[[1]]), n = length(idx), imputation_events = events,
       imputation_basis = basis$diagnostics, imputation_diagnostics = diagnostics)
}

fit_methods <- function(dat, truth = NULL, reference = TRUE, m = 10, maxit = 5, seed = 1, confidence = 0.95) {
  names <- c(if(reference) "complete_reference", "complete_case", "mean_imputation", "mi_simple", "mi_design")
  original <- dat
  if (reference) {
    stopifnot("x_original" %in% colnames(dat)); original$x <- dat$x_original
  }
  records <- lapply(names, function(method) {
    warnings <- character(); start <- proc.time()[["elapsed"]]
    record <- tryCatch(withCallingHandlers({
      result <- switch(method,
        complete_reference = fit_one(original),
        complete_case = fit_one(dat, TRUE),
        mean_imputation = {
          d <- dat; domain <- d$eligible & !is.na(d$y); d$x[domain & is.na(d$x)] <- mean(d$x[domain], na.rm = TRUE); fit_one(d)
        },
        mi_simple = fit_mi(dat, FALSE, m, maxit, seed),
        mi_design = fit_mi(dat, TRUE, m, maxit, seed))
      se <- sqrt(result$v); crit <- qt((1+confidence)/2, df = result$df)
      if (!all(is.finite(c(result$q, se, crit)))) stop("Invalid pooled interval")
      c(list(method = method, status = "ok", estimate = result$q, variance = result$v, se = se,
             df = result$df, lower = result$q - crit*se, upper = result$q + crit*se, n = result$n,
             truth = truth, covered = if(is.null(truth)) NULL else abs(result$q-truth) <= crit*se),
        list(imputation_events = if(is.null(result$imputation_events)) list() else result$imputation_events,
             imputation_basis = if(is.null(result$imputation_basis)) list() else result$imputation_basis,
             imputation_diagnostics = if(is.null(result$imputation_diagnostics)) list() else result$imputation_diagnostics))
    }, warning = function(w) { warnings <<- c(warnings, conditionMessage(w)); invokeRestart("muffleWarning") }),
    error = function(e) list(method = method, status = "failed", error = conditionMessage(e), truth = truth,
                             error_code = if(is.null(e$error_code)) "fit_error" else e$error_code,
                             imputation_basis = if(is.null(e$imputation_basis)) list() else e$imputation_basis))
    record$elapsed_seconds <- proc.time()[["elapsed"]] - start
    record$warnings <- as.list(unique(warnings))
    record
  })
  records
}

# Pair samples across conditions. Separate missingness and MI streams even for large grids.
simulation_seeds <- function(seed, repetitions, scenarios, rep, index) {
  stride <- max(100, scenarios + 1)
  sample <- seed + rep * stride
  missing <- sample + index
  mi <- missing + max(500000, (repetitions + 1) * stride)
  if (mi > .Machine$integer.max) stop("Simulation exceeds the supported R seed range")
  list(sample = sample, missing = missing, mi = mi)
}

main <- function(job) {
  cfg <- job$config
  if (job$operation == "simulate") {
    dir.create(job$checkpoint_dir, recursive = TRUE, showWarnings = FALSE)
    profile <- cfg$profiles[[job$profile]]
    scenarios <- length(cfg$missingness$mechanisms) * length(cfg$missingness$rates)
    scenario_index <- 0
    for (mechanism in cfg$missingness$mechanisms) for(rate in cfg$missingness$rates) {
      scenario_index <- scenario_index+1
      scenario <- paste0(mechanism, "_", sprintf("%02d", round(rate*100)))
      for (rep in seq_len(profile$repetitions)) {
        seeds <- simulation_seeds(cfg$seed, profile$repetitions, scenarios, rep, scenario_index)
        file <- file.path(job$checkpoint_dir, sprintf("%s_r%04d.json", scenario, rep))
        if (file.exists(file)) {
          check <- tryCatch(fromJSON(file, simplifyVector = FALSE), error = function(e) NULL)
          if (!is.null(check) && length(check$records) == 5 && check$replicate == rep && check$scenario == scenario &&
              isTRUE(check$sample_seed == seeds$sample) && isTRUE(check$missing_seed == seeds$missing) &&
              isTRUE(check$mi_seed == seeds$mi)) {
            cat("RESUME", scenario, rep, "\n"); next
          }
          file.rename(file, paste0(file, ".corrupt_", format(Sys.time(), "%Y%m%d%H%M%S")))
        }
        sample_seed <- seeds$sample
        sample <- population_sample(cfg, sample_seed)
        amputed <- amputate(sample$data, mechanism, rate, seeds$missing)
        amputed$data$x_original <- sample$data$x
        records <- fit_methods(amputed$data, sample$truth, TRUE, profile$imputations, profile$iterations,
                               seeds$mi, cfg$confidence)
        save_json(list(scenario = scenario, mechanism = mechanism, rate = rate, replicate = rep,
                       sample_seed = sample_seed, missing_seed = seeds$missing, mi_seed = seeds$mi,
                       population_n = sample$population_n, sample_n = nrow(sample$data),
                       truth = sample$truth, missing_fraction = amputed$fraction, records = records), file)
        cat("DONE", scenario, rep, "/", profile$repetitions, "\n"); flush.console()
      }
    }
  } else if (job$operation == "analyze") {
    dat <- read.csv(job$data_path, fileEncoding = "UTF-8")
    dat$eligible <- as.logical(dat$eligible)
    records <- fit_methods(dat, NULL, FALSE, cfg$nhanes$imputations, cfg$nhanes$iterations, cfg$seed, cfg$confidence)
    save_json(list(source = "NHANES 2015-2016", records = records), job$output_path)
    cat("NHANES analysis complete\n")
  } else stop("Unknown operation")
}

if (sys.nframe() == 0L) main(fromJSON(commandArgs(trailingOnly = TRUE)[[1]], simplifyVector = TRUE))
