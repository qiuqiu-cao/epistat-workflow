# Independent numerical computations; no production pooling helper is the reference.
args<-commandArgs(trailingOnly=TRUE)
source(args[1],encoding="UTF-8");source(args[2],encoding="UTF-8")
check<-function(x,msg) if(!isTRUE(x)) stop(msg)
near<-function(a,b,tol=1e-9) check(all(is.finite(c(a,b))) && max(abs(a-b))<=tol*max(1,max(abs(b))),"Numerical reference mismatch")
evidence<-list()
ids<-c("b:r0000001","a:r0000001")
actual<-stream_plan(7241,"development",ids)
RNGkind("L'Ecuyer-CMRG","Inversion","Rejection");set.seed(7241)
seed<-.Random.seed
for(i in seq_along(actual)) {
  check(actual[[i]]$task_id==sort(ids)[i],"Task ordering mismatch")
  sub<-seed
  for(name in component_names) {
    check(identical(as.integer(unlist(actual[[i]]$components[[name]])),sub),"CMRG reference vector mismatch")
    assign(".Random.seed",sub,envir=.GlobalEnv);first<-runif(8)
    set_stream(actual[[i]]$components[[name]]);near(runif(8),first,0)
    sub<-parallel::nextRNGSubStream(sub)
  }
  seed<-parallel::nextRNGStream(seed)
}
formal<-stream_plan(7241,"formal",ids)
check(!identical(actual[[1]]$components$population,formal[[1]]$components$population),"Phase streams collided")
evidence$cmrg<-list(reference="Direct R RNGkind/set.seed/nextRNGStream/nextRNGSubStream vector and draw reconstruction",tasks=2,components=6,
                    phase_distinct=TRUE,formal_execution=FALSE,vectors=actual)
p<-list(strata=3,clusters_per_stratum=11,cluster_size=9,sampled_clusters=c(4,5,6),cluster_sd=.7)
streams<-actual[[1]]$components
pop<-runtime_population(p,streams$population)
assign(".Random.seed",as.integer(unlist(streams$population)),envir=.GlobalEnv)
stratum<-rep(1:3,each=99);psu<-rep(1:33,each=9);u<-rnorm(33,sd=.7);z<-rnorm(297);sex<-rbinom(297,1,.5)
x<-.65*(stratum-2)+.4*u[psu]+.3*z+rnorm(297)
y<-2+.7*x+.4*z+.2*sex+.25*(stratum-2)+u[psu]+rnorm(297)
near(as.matrix(pop),as.matrix(data.frame(x,y,z,sex,stratum,psu)),0)
X<-cbind(1,x,z,sex);truth<-drop(solve(crossprod(X),crossprod(X,y)))[2]
near(truth,unname(coef(lm(y~x+z+sex,data=pop))["x"]))
check(abs(truth-.7)>1e-8,"Truth inadvertently structural")
d<-runtime_sample(pop,p,streams$sample)
near(sum(d$weight),nrow(pop));check(nrow(d)==9*sum(p$sampled_clusters),"Whole PSU sample size")
for(h in 1:3) {near(d$inclusion_probability[d$stratum==h],rep(p$sampled_clusters[h]/11,9*p$sampled_clusters[h]))}
evidence$finite_truth<-list(census_normal_equations=truth,generator_coefficient=.7,population_n=nrow(pop),sample_n=nrow(d),sum_weights=sum(d$weight))
manual_fit<-function(dat) {
  domain<-dat$eligible & complete.cases(dat[,c("x","y","z","sex")]);X<-cbind(1,dat$x,dat$z,dat$sex)
  active<-X[domain,,drop=FALSE];w<-dat$weight[domain]
  bread<-solve(crossprod(active,w*active));beta<-drop(bread%*%crossprod(active,w*dat$y[domain]))
  score<-matrix(0,nrow(dat),4);score[domain,]<-active*(w*drop(dat$y[domain]-active%*%beta));meat<-matrix(0,4,4)
  for(h in sort(unique(dat$stratum))) {
    rows<-which(dat$stratum==h);totals<-rowsum(score[rows,,drop=FALSE],dat$psu[rows]);n<-nrow(totals)
    center<-sweep(totals,2,colMeans(totals),"-");fpc<-if("fpc" %in% names(dat)) 1-n/unique(dat$fpc[rows]) else 1
    meat<-meat+fpc*n/(n-1)*crossprod(center)
  }
  list(q=beta[2],v=(bread%*%meat%*%bread)[2,2],df=nrow(unique(dat[,c("stratum","psu")]))-length(unique(dat$stratum))-3)
}
ref<-manual_fit(d);fit<-fit_one(d);near(fit$q,ref$q);near(fit$v,ref$v);near(fit$df,ref$df)
no_fpc<-d;no_fpc$fpc<-NULL;check(fit_one(no_fpc)$v>fit$v,"FPC did not reduce linearization variance")
evidence$independent_design<-list(q=fit$q,reference_q=ref$q,variance=fit$v,reference_variance=ref$v,df=fit$df)
values<-c(2,7,11,16);combinations<-combn(4,2);means<-variances<-numeric(ncol(combinations))
for(i in seq_len(ncol(combinations))) {
  rows<-combinations[,i];dat<-data.frame(y=values[rows],stratum=1,psu=rows,weight=2,fpc=4)
  result<-survey::svymean(~y,make_design(dat));means[i]<-coef(result)[1];variances[i]<-vcov(result)[1,1]
}
exact<-mean((means-mean(values))^2);near(mean(variances),exact)
near(exact,(1-2/4)*var(values)/2)
evidence$enumerated_fpc<-list(samples=6,empirical_design_variance=exact,mean_estimated_variance=mean(variances),known_fpc_formula=(1-2/4)*var(values)/2)
d$x_original<-d$x
for(method in c("mi_simple","mi_design")) {
  result<-runtime_fit(d,method,list(imputations=4,iterations=2),streams)
  near(result$q,fit$q,0);near(result$v,fit$v,0);near(result$df,fit$df,0)
  check(result$variance_decomposition$no_missing_degenerate,"No-missing branch not recorded")
}
evidence$no_missing<-list(exact_complete_q_v_df=TRUE,explicit_degenerate_branch=TRUE,
    qualification="This is an explicit no-missing branch, not a claim that MIcombine B=0 automatically preserves complete df")
missing<-runtime_missing(d,"MAR",.3,streams$missing)$data;missing$x_original<-d$x
basis<-imputation_basis(missing,TRUE)
assign(".Random.seed",as.integer(unlist(streams[["imputation:mi_design"]])),envir=.GlobalEnv)
method<-rep("",ncol(basis$data));names(method)<-names(basis$data);method["x"]<-"norm"
pm<-matrix(0,ncol(basis$data),ncol(basis$data),dimnames=list(names(basis$data),names(basis$data)));pm["x",setdiff(names(basis$data),"x")]<-1
imp<-mice(basis$data,m=4,maxit=2,method=method,predictorMatrix=pm,seed=NA,printFlag=FALSE,remove.collinear=FALSE,remove.constant=FALSE)
fits<-lapply(1:4,function(i) {completed<-missing;completed$x[basis$idx]<-complete(imp,i)$x;manual_fit(completed)})
q<-vapply(fits,function(f) f$q,numeric(1));v<-vapply(fits,function(f) f$v,numeric(1))
U<-mean(v);B<-var(q);T<-U+(1+1/4)*B;r<-(1+1/4)*B/U
old_df<-3*(1+1/r)^2;complete_df<-min(vapply(fits,function(f) f$df,numeric(1)))
obs_df<-((complete_df+1)/(complete_df+3))*complete_df*U/(U+B)
df<-1/(1/old_df+1/obs_df)
actual_mi<-runtime_fit(missing,"mi_design",list(imputations=4,iterations=2),streams)
near(actual_mi$q,mean(q));near(actual_mi$v,T);near(actual_mi$df,df)
near(actual_mi$variance_decomposition$finite_m_addition,B/4)
evidence$independent_pooling<-list(q=actual_mi$q,reference_q=mean(q),variance=actual_mi$v,reference_variance=T,df=actual_mi$df,reference_df=df,
     within=U,between=B,finite_m_addition=B/4,completion_estimates=as.list(q))
bad<-missing;bad$x[bad$psu==min(bad$psu)]<-NA_real_
error<-tryCatch({runtime_fit(bad,"mi_design",list(imputations=4,iterations=2),streams);NULL},error=function(e)e)
check(inherits(error,"error") && error$error_code=="unsupported_in_domain_psu","Missing PSU support silently fell back")
rank_bad<-d;rank_bad$x<-1
error2<-tryCatch({fit_one(rank_bad);NULL},error=function(e)e)
check(inherits(error2,"error"),"Rank deficient x silently accepted")
census<-d;census$fpc<-unlist(p$sampled_clusters)[d$stratum]
error3<-tryCatch({fit_one(census);NULL},error=function(e)e)
check(inherits(error3,"error"),"Zero census variance boundary unexpectedly accepted")
evidence$failure_boundaries<-list(unsupported_psu_error=error$error_code,rank_deficient_error=conditionMessage(error2),
     zero_census_variance_error=conditionMessage(error3),qualification="Existing helper requires strictly positive variance; census zero-variance intervals are unsupported, not silently repaired")
jsonlite::write_json(evidence,args[3],auto_unbox=TRUE,pretty=TRUE,digits=17,na="null",null="null")
cat("ALL_INTERVAL_INDEPENDENT_REFERENCES_PASSED\n")
