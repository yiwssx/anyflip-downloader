# Build a self-contained Go application with its embedded Web GUI.
FROM golang:1.26.12-alpine@sha256:4d2cf55d41880773be5cf6ad35fbdd53d3555d44e476a7892594482eac973bbe AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
ENV CGO_ENABLED=0
RUN go build -trimpath -ldflags="-s -w" -o /out/anyflip-downloader .

# Use a non-root runtime with CA certificates for verified TLS.
FROM alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f
RUN apk add --no-cache ca-certificates \
    && addgroup -S -g 10001 anyflip \
    && adduser -S -D -H -u 10001 -G anyflip anyflip \
    && mkdir -p /data/jobs \
    && chown -R 10001:10001 /data
COPY --from=build /out/anyflip-downloader /usr/local/bin/anyflip-downloader
USER 10001:10001
WORKDIR /data
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/anyflip-downloader"]
CMD ["--help"]
