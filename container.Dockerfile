FROM alpine:3.24.4 AS gprofiler

# pick up security fixes released after the base image was published
RUN apk upgrade --no-cache

ARG ARCH
ARG EXE_PATH=build/${ARCH}/gprofiler
# lets gProfiler know it is running in a container
ENV GPROFILER_IN_CONTAINER=1
COPY ${EXE_PATH} /gprofiler
RUN chmod +x /gprofiler

ENTRYPOINT ["/gprofiler"]
