# Isolated task-level CMRG engine. Legacy numerical helpers are sourced unchanged.
.libPaths(c(Sys.getenv("R_LIBS_USER"), .libPaths()))
suppressPackageStartupMessages(library(jsonlite))
component_names <- c("population", "sample", "missing", "imputation:mi_simple", "imputation:mi_design", "bootstrap")
set_stream <- function(value) {
  value <- as.integer(unlist(value))
  if(length(value)!=7L || value[1]!=10407L || anyNA(value)) stop("Invalid CMRG stream")
  assign(".Random.seed", value, envir=.GlobalEnv)
}
stream_plan <- function(seed, phase, ids) {
  RNGkind("L'Ecuyer-CMRG", "Inversion", "Rejection"); set.seed(as.integer(seed))
  # Phase separation changes initialization, not worker-index scheduling.
  # Development seed is positive; formal seed is its negative counterpart.
  if(phase=="formal") set.seed(-as.integer(seed))
  if(!phase %in% c("development","formal")) stop("Unsupported phase")
  next_task <- .Random.seed
  out <- lapply(sort(ids), function(id) {
    task <- next_task; next_task <<- parallel::nextRNGStream(next_task)
    sub <- task
    values <- lapply(component_names, function(name) {
      value <- as.list(sub); sub <<- parallel::nextRNGSubStream(sub); value
    })
    names(values) <- component_names
    list(task_id=id, kind="L'Ecuyer-CMRG", phase=phase, components=values)
  })
  out
}
runtime_population <- function(p, stream) {
  set_stream(stream)
  H<-p$strata; C<-p$clusters_per_stratum; K<-p$cluster_size
  stratum<-rep(seq_len(H), each=C*K); psu<-rep(seq_len(H*C),each=K)
  u<-rnorm(H*C,sd=p$cluster_sd); z<-rnorm(length(psu)); sex<-rbinom(length(psu),1,.5)
  x<-.65*(stratum-(H+1)/2)+.4*u[psu]+.3*z+rnorm(length(psu))
  y<-2+.7*x+.4*z+.2*sex+.25*(stratum-(H+1)/2)+u[psu]+rnorm(length(psu))
  data.frame(x,y,z,sex,stratum,psu)
}
runtime_sample <- function(pop,p,stream) {
  set_stream(stream); H<-p$strata; C<-p$clusters_per_stratum
  selected<-unlist(lapply(seq_len(H),function(h) sample(((h-1)*C+1):(h*C),p$sampled_clusters[[h]])))
  d<-pop[pop$psu %in% selected,]
  d$inclusion_probability<-unlist(p$sampled_clusters)[d$stratum]/C
  d$weight<-1/d$inclusion_probability; d$fpc<-C; d$eligible<-TRUE; d
}
runtime_missing <- function(dat,mechanism,rate,stream) {
  set_stream(stream)
  if(rate==0) return(list(data=dat,fraction=0))
  score<-switch(mechanism,MCAR=rep(0,nrow(dat)),
      MAR=.7*as.numeric(scale(dat$z))+.5*as.numeric(scale(dat$y)),
      MNAR=.9*as.numeric(scale(dat$x)),stop("Unsupported mechanism"))
  a<-uniroot(function(a) mean(plogis(a+score))-rate,c(-30,30))$root
  mask<-runif(nrow(dat))<plogis(a+score); dat$x[mask]<-NA_real_
  list(data=dat,fraction=mean(mask))
}
runtime_fit <- function(dat,method,mi,streams) {
  if(method=="complete_reference") {d<-dat;d$x<-d$x_original; result<-fit_one(d)}
  else if(method=="complete_case") result<-fit_one(dat,TRUE)
  else if(method=="mean_imputation") {
    d<-dat; domain<-imputation_domain(d)
    d$x[domain & is.na(d$x)]<-mean(d$x[domain],na.rm=TRUE);result<-fit_one(d)
  } else if(method %in% c("mi_simple","mi_design")) {
    if(!anyNA(dat$x[imputation_domain(dat)])) {
      result<-fit_one(dat)
      result$variance_decomposition<-list(within=result$v,between=0,finite_m_addition=0,total=result$v,
                  imputations=mi$imputations,no_missing_degenerate=TRUE)
      return(result)
    }
    set_stream(streams[[paste0("imputation:",method)]])
    # NA deliberately prevents the legacy helper/mice from calling set.seed().
    result<-fit_mi(dat,method=="mi_design",mi$imputations,mi$iterations,seed=NA)
    pool<-result$imputation_diagnostics$pooling
    result$variance_decomposition<-list(within=pool$within_variance,between=pool$between_variance,
             finite_m_addition=pool$between_variance/mi$imputations,total=result$v,
             imputations=mi$imputations,no_missing_degenerate=FALSE)
    return(result)
  } else stop("Unsupported method")
  result$variance_decomposition<-list(within=result$v,between=0,finite_m_addition=0,total=result$v,
                         imputations=0,no_missing_degenerate=FALSE)
  result
}
runtime_task <- function(job) {
  cfg<-job$config; scenario<-job$scenario; streams<-job$rng$components
  pop<-runtime_population(scenario$population,streams$population)
  truth<-unname(coef(lm(y~x+z+sex,data=pop))[["x"]])
  sampled<-runtime_sample(pop,scenario$population,streams$sample)
  missing<-runtime_missing(sampled,scenario$missingness$mechanism,scenario$missingness$rate,streams$missing)
  dat<-missing$data; dat$x_original<-sampled$x
  records<-lapply(sort(unlist(cfg$methods)),function(method) {
    warnings<-character()
    result<-tryCatch(withCallingHandlers({
      fit<-runtime_fit(dat,method,cfg$mi,streams)
      se<-sqrt(fit$v); critical<-qt((1+cfg$confidence)/2,fit$df)
      if(!all(is.finite(c(fit$q,fit$v,se,fit$df,critical))) || fit$v<=0 || fit$df<=0) stop("Invalid interval")
      list(method=method,status="ok",error=NULL,error_code=NULL,estimate=fit$q,variance=fit$v,se=se,df=fit$df,
           lower=fit$q-critical*se,upper=fit$q+critical*se,covered=abs(fit$q-truth)<=critical*se,n=fit$n,
           variance_decomposition=fit$variance_decomposition,
           imputation_basis=fit$imputation_basis,imputation_diagnostics=fit$imputation_diagnostics)
    },warning=function(w) {warnings<<-c(warnings,conditionMessage(w));invokeRestart("muffleWarning")}),
    error=function(e) list(method=method,status="failed",error=conditionMessage(e),
       error_code=if(is.null(e$error_code)) "fit_error" else e$error_code,estimate=NULL,variance=NULL,se=NULL,df=NULL,
       lower=NULL,upper=NULL,covered=NULL,n=NULL,variance_decomposition=NULL,imputation_basis=e$imputation_basis))
    result$warnings<-as.list(unique(warnings));result
  })
  list(task_id=job$task_id,scenario_id=scenario$id,replicate=job$replicate,truth=truth,population_n=nrow(pop),sample_n=nrow(sampled),
       missing_fraction=missing$fraction,rng=job$rng,records=records,
       inference_scope="Simulation setting; finite-population census OLS truth; MNAR not corrected by assumption")
}
dependencies <- function() {
  lapply(sort(loadedNamespaces()),function(p) list(name=p,version=as.character(packageVersion(p)),path=find.package(p)))
}
main_interval <- function(job) {
  source(job$legacy_engine,encoding="UTF-8")
  if(job$operation=="plan") value<-list(streams=stream_plan(job$seed,job$phase,unlist(job$task_ids)),dependencies=dependencies(),R=as.character(getRversion()),R_home=R.home())
  else if(job$operation=="task") {
    value<-tryCatch(runtime_task(job),error=function(e) list(task_id=job$task_id,scenario_id=job$scenario$id,
                    replicate=job$replicate,rng=job$rng,worker_error=conditionMessage(e)))
    value$dependencies<-dependencies()
  } else stop("Unsupported operation")
  jsonlite::write_json(value,job$output,auto_unbox=TRUE,digits=17,na="null",null="null",pretty=TRUE)
}
if(sys.nframe()==0L) main_interval(jsonlite::fromJSON(commandArgs(trailingOnly=TRUE)[1],simplifyVector=FALSE))
