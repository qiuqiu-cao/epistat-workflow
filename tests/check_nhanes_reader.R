.libPaths(c(Sys.getenv("R_LIBS_USER"), .libPaths()))
args <- commandArgs(trailingOnly = TRUE)
raw_dir <- args[[1]]
dem <- haven::read_xpt(file.path(raw_dir, "DEMO_I.xpt"))
bpx <- haven::read_xpt(file.path(raw_dir, "BPX_I.xpt"))
bmx <- haven::read_xpt(file.path(raw_dir, "BMX_I.xpt"))
dat <- merge(dem[, c("SEQN", "RIDSTATR", "RIDAGEYR", "WTMEC2YR")],
             bpx[, c("SEQN", "BPXSY1", "BPXSY2", "BPXSY3")],
             by = "SEQN", all.x = TRUE, sort = TRUE)
dat <- merge(dat, bmx[, c("SEQN", "BMXBMI")], by = "SEQN", all.x = TRUE, sort = TRUE)
dat <- dat[dat$RIDSTATR == 2 & dat$WTMEC2YR > 0, ]
readings <- as.matrix(dat[, c("BPXSY1", "BPXSY2", "BPXSY3")])
readings[readings <= 0] <- NA_real_
sbp <- rowMeans(readings, na.rm = TRUE)
sbp[is.nan(sbp)] <- NA_real_
adults <- dat$RIDAGEYR >= 20
result <- list(
  demo_rows = nrow(dem), bpx_rows = nrow(bpx), bmx_rows = nrow(bmx),
  zero_mec_weights = sum(dem$WTMEC2YR == 0, na.rm = TRUE),
  interview_only_n = sum(dem$RIDSTATR == 1, na.rm = TRUE),
  interview_only_weight_values = unname(unique(dem$WTMEC2YR[dem$RIDSTATR == 1])),
  bpx_systolic_zero_counts = vapply(c("BPXSY1", "BPXSY2", "BPXSY3"),
                                  function(v) sum(bpx[[v]] == 0, na.rm = TRUE), numeric(1)),
  examined_positive_weight = nrow(dat),
  adult_examined = sum(adults),
  bmi_missing_adults = sum(is.na(dat$BMXBMI[adults])),
  sbp_missing_adults = sum(is.na(sbp[adults])),
  adult_observed_bmi_sbp = sum(!is.na(dat$BMXBMI[adults]) & !is.na(sbp[adults])),
  analysis_domain_n = sum(adults & !is.na(sbp)),
  full_design_sbp_nonmissing = sum(!is.na(sbp)),
  sbp_all_valid_mean = mean(sbp, na.rm = TRUE),
  sbp_adult_valid_mean = mean(sbp[adults], na.rm = TRUE),
  haven_version = as.character(packageVersion("haven"))
)
jsonlite::write_json(result, args[[2]], auto_unbox = TRUE, pretty = TRUE, digits = 16,
                     na = "null", null = "null")
if (length(args) >= 3) {
  dat$SBP <- sbp
  write.csv(dat[, c("SEQN", "RIDAGEYR", "WTMEC2YR", "BMXBMI", "SBP")], args[[3]],
            row.names = FALSE, na = "", fileEncoding = "UTF-8")
}
cat("NHANES_HAVEN_REFERENCE_READ_COMPLETE\n")
