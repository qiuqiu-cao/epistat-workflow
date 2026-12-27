# Deterministic sensitivity analysis for unweighted first exits at a fixed horizon.
# Columns of a bin: a target, b competing, c censored. Later subjects stay at risk.
risk_table <- function(x,n) {
    stopifnot(is.matrix(x), nrow(x)>0, ncol(x)==3, all(is.finite(x)), all(x>=0),
              all(x==floor(x)), length(n)==1, is.finite(n), n==floor(n), n>sum(x))
    y <- n-c(0,head(cumsum(rowSums(x)),-1))
    a <- x[,1]; b <- x[,2]; c0 <- x[,3]; r <- y-a-b-c0
    # Conditional increment in target probability, survival multiplier, for each order.
    list(y=y, l=a/y, u=(y-b)/y*a/(r+a),
         sl=(y-a)/y*r/(r+b), su=(y-b)/y*r/(r+a))
}

bounds <- function(x,n) {
    p <- risk_table(x,n)
    sum_path <- function(f,s) sum(f*c(1,head(cumprod(s),-1)))
    c(lower=sum_path(p$l,p$sl), upper=sum_path(p$u,p$su))
}

components <- function(x,n) {
    p <- risk_table(x,n)
    size <- nrow(x)
    # G[i] is conditional target incidence strictly after i under lower orders.
    g <- numeric(size)
    if(size>1) for(i in (size-1):1) g[i] <- p$l[i+1]+p$sl[i+1]*g[i+1]
    scale <- c(1,head(cumprod(p$su),-1))*x[,3]/p$y
    target <- scale*x[,1]*(1-g)/(p$y-x[,2]-x[,3])
    competing <- scale*x[,2]*g/(p$y-x[,1]-x[,3])
    list(target=target,competing=competing,total=target+competing)
}

# Independent calculation: update event counts sequentially, including empty bins.
direct <- function(x,n,upper) {
    f <- 0; s <- 1; y <- n
    for(i in seq_len(nrow(x))) {
        for(j in if(upper[i]) c(2,3,1) else c(1,3,2)) {
            k <- x[i,j]
            if(j==1) f <- f+s*k/y
            if(j!=3) s <- s*(1-k/y)
            y <- y-k
        }
    }
    f
}

refine <- function(x,z,keep) {
    do.call(rbind,lapply(seq_len(nrow(x)),function(i) {
        if(i %in% keep) z[(3*i-2):(3*i),,drop=FALSE] else x[i,,drop=FALSE]
    }))
}

probe <- function(d, cfg) {
    stopifnot(all(c("id","status","time") %in% names(d)),!anyNA(d),!anyDuplicated(d$id),
              all(d$status %in% 0:2), all(is.finite(d$time)),all(d$time>0),
              all(d$time==floor(d$time)),cfg$horizon%%cfg$coarse==0,cfg$coarse==3*cfg$fine,
              cfg$fine>=3,cfg$horizon>0,cfg$threshold>=0)
    n <- nrow(d); use <- d$time<=cfg$horizon
    tab <- function(w) {
        bin <- ceiling(d$time[use]/w)
        m <- cfg$horizon/w
        vapply(c(1,2,0),function(code) tabulate(bin[d$status[use]==code],nbins=m),integer(m))
    }
    x <- tab(cfg$coarse)
    count <- nrow(x); eps <- cfg$epsilon
    stopifnot(cfg$budget<=count, cfg$budget>=0)
    cx <- components(x,n)
    # Fix both priority lists without reference to within-bin times or fine counts.
    priority <- order(-cx$total,seq_len(count))
    exits <- order(-rowSums(x),seq_len(count))
    old <- bounds(x,n)
    switched <- vapply(0:count,function(i) direct(x,n,seq_len(count)<=i),numeric(1))
    no_censor <- x
    no_censor[,3] <- 0 # analytical control: those records stay at risk through the horizon
    checks <- c(additivity=abs(sum(cx$total)-diff(old)[[1]]),
                switches=max(abs(diff(switched)-cx$total)),
                scale=max(abs(unlist(components(7*x,7*n))-unlist(cx)),abs(bounds(7*x,7*n)-old)),
                no_censor=abs(diff(bounds(no_censor,n))[[1]]))
    stopifnot(all(checks<eps), min(cx$total)>=-eps)
    z <- tab(cfg$fine)
    stopifnot(all(rowsum(z,rep(seq_len(count),each=3))==x))
    span <- function(ix) unname(diff(bounds(refine(x,z,ix),n)))
    series <- vapply(0:count,function(i) span(head(priority,i)),numeric(1))
    stopifnot(all(diff(series)<=eps), min(series)>=-eps)
    candidates <- which(series<=cfg$threshold)-1
    k <- if(length(candidates)) candidates[1] else NA_integer_
    chosen <- if(is.na(k)) count else k
    # Validate selected mixtures by an independent implementation on ordered sub-times.
    reference <- function(i) {
        bin <- ceiling(d$time/cfg$coarse)
        third <- ifelse(bin %in% head(priority,i), ceiling(d$time/cfg$fine)-3*(bin-1),1)
        status <- factor(d$status,levels=c(0,1,2),labels=c("censor","target","competing"))
        estimate <- function(offset) {
            t <- (bin-1)*9+(third-1)*3+offset[d$status+1]
            fit <- survival::survfit(survival::Surv(t,status) ~ 1,se.fit=FALSE)
            tail(fit$pstate[fit$time<=count*9,"target"],1)
        }
        estimate(c(2,3,1))-estimate(c(2,1,3))
    }
    indexes <- unique(c(0,cfg$budget,max(0,chosen-1),chosen,count))
    reference_widths <- vapply(indexes,reference,numeric(1))
    stopifnot(max(abs(reference_widths-series[indexes+1]))<eps)
    list(n=n, later=sum(!use), coarse=as.list(old), fine=as.list(bounds(z,n)), checks=as.list(checks),
         contributions=cx, rank=priority, exit_rank=exits, widths=series,
         first_passing_prefix=k, indexes_checked=indexes, reference_widths=reference_widths,
         priority_at_budget=series[cfg$budget+1], exits_at_budget=span(head(exits,cfg$budget)),
         passes_budget=if(series[1]<=cfg$threshold) "already_met" else
                        if(series[cfg$budget+1]<=cfg$threshold) "yes" else "no")
}

counterexample <- function() {
    # Synthetic grouped counts only. Both meaningful subgroups in bin 1 remain tied.
    z <- rbind(c(3,0,3),c(0,0,0),c(0,0,0),c(1,0,0),c(0,0,0),c(0,0,1))
    x <- rowsum(z,c(1,1,1,2,2,2))
    w <- function(ix) unname(diff(bounds(refine(x,z,ix),40)))
    contribution <- components(x,40)$total
    stopifnot(contribution[1]>contribution[2],abs(w(1)-w(NULL))<1e-12,w(2)<w(1))
    list(scope="synthetic",n=40,contribution=contribution,original=w(NULL),first=w(1),second=w(2))
}

if(sys.nframe()==0L) {
    args <- commandArgs(trailingOnly=TRUE)
    stopifnot(length(args)==3)
    cfg <- jsonlite::read_json(args[1],simplifyVector=TRUE)
    output <- list(R=R.version.string,survival=as.character(packageVersion("survival")),
                   origin=probe(read.csv(args[2]),cfg),holdout=probe(read.csv(args[3]),cfg),
                   counterexample=counterexample())
    cat(jsonlite::toJSON(output,auto_unbox=TRUE,digits=NA,na="null"))
}
