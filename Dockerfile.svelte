# Production Svelte-only image: build Vite assets in a separate Node stage.
# The Go build tag makes missing frontend mode select Svelte and explicitly
# rejects legacy; invalid assets fail closed. Node is absent at runtime.
FROM node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS frontend-build
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ENV SUI_EMBED_BUILD=1
RUN npm run check && npm run build

FROM golang:1.26.12-alpine@sha256:4d2cf55d41880773be5cf6ad35fbdd53d3555d44e476a7892594482eac973bbe AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
COPY --from=frontend-build /src/frontend/dist/ ./web/svelte/
ENV CGO_ENABLED=0
RUN go build -tags=svelte_only -trimpath -ldflags="-s -w" -o /out/anyflip-downloader .

FROM alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f
ARG SOURCE_COMMIT=unknown
LABEL org.opencontainers.image.source="https://github.com/yiwssx/anyflip-downloader" \
      org.opencontainers.image.revision="$SOURCE_COMMIT" \
      org.opencontainers.image.title="RCAT AnyFlip Downloader Svelte UI" \
      th.ac.rcat.anyflip.frontend="svelte-only"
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
