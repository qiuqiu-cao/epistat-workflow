args <- commandArgs(TRUE)
data("api", package = "survey")
d <- data.frame(stratum=1L, psu=apiclus1$dnum, wt=apiclus1$pw, domain=as.integer(apiclus1$stype=="H"), value=apiclus1$api00, fpc=apiclus1$fpc)
write.csv(d, args[1], row.names=FALSE, na="")
