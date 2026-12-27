# Post hoc finite search. Use installed source, not the primary script's tables or components.
x <- survival::pbc
stopifnot(nrow(x)==418, sum(x$time>1800)>0)
pool <- 1:60
# Compute a conditional target increment and survival multiplier by processing each exit.
factor_pair <- function(i,parts,reverse) {
    left <- 30*(i-1)
    y <- sum(x$time>left)
    f <- 0; s <- 1
    for(j in seq_len(parts)) {
        in_group <- x$time>left+(j-1)*30/parts & x$time<=left+j*30/parts
        for(code in if(reverse) c(1,0,2) else c(2,0,1)) {
            k <- sum(in_group & x$status==code)
            if(code==2) f <- f+s*k/y
            if(code!=0) s <- s*(1-k/y)
            y <- y-k
        }
    }
    c(f,s)
}
pairs <- function(reverse) vapply(pool,function(i) c(factor_pair(i,1,reverse),factor_pair(i,3,reverse)),numeric(4))
lo <- pairs(FALSE); hi <- pairs(TRUE)
# Batch the backward recursion by subsets in bounded chunks.
width <- function(ix) {
    n <- ncol(ix)
    l <- u <- numeric(n)
    for(i in 60:1) {
        fine <- colSums(ix==i)>0
        l <- lo[1,i]+(lo[3,i]-lo[1,i])*fine+(lo[2,i]+(lo[4,i]-lo[2,i])*fine)*l
        u <- hi[1,i]+(hi[3,i]-hi[1,i])*fine+(hi[2,i]+(hi[4,i]-hi[2,i])*fine)*u
    }
    u-l
}
run <- function(k) {
    selected <- if(k==0) matrix(integer(),nrow=0,ncol=1) else combn(pool,k)
    groups <- split(seq_len(ncol(selected)),ceiling(seq_len(ncol(selected))/15000))
    w <- unlist(lapply(groups,function(j) width(selected[,j,drop=FALSE])),use.names=FALSE)
    stopifnot(length(w)==choose(60,k), all(is.finite(w)),min(w)>=0,min(abs(w-.001))>1e-12)
    list(k=k,total=length(w),passing=sum(w<=.001),minimum=min(w),best=as.list(selected[,which.min(w)]))
}
out <- lapply(0:4,run)
cat(jsonlite::toJSON(list(survival=as.character(packageVersion("survival")),results=out),
                     auto_unbox=TRUE,digits=NA))
