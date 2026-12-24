# syntax=docker/dockerfile:1

# The public site (website/), built and started by docker/run_site.sh. It is an
# image of its own: no database code, no settings and no key. What it shares
# with the editor is how a page looks: the renderer, the stylesheets and KaTeX,
# and the OpenPGP library that checks a signature.

FROM python:3.14-alpine AS builder
LABEL app.blogger.build=true
WORKDIR /build
COPY website/requirements.txt .
RUN pip install --no-cache-dir --only-binary=:all: --prefix=/install -r requirements.txt

FROM python:3.14-alpine
LABEL app.blogger.build=true
# The same fixed uid as the editor's image (docker/Dockerfile): the socket
# belongs to it, and nobody else may open it.
RUN addgroup -S -g 10001 app \
 && adduser -S -u 10001 -G app -h /app -s /sbin/nologin app \
 && python -m pip uninstall --yes --quiet pip
WORKDIR /app
RUN mkdir socket && chown app:app socket && chmod 700 socket
COPY --from=builder /install /usr/local
COPY website ./website
COPY static/js/md.js ./static/js/
COPY static/css/post.css static/css/site.css ./static/css/
COPY static/vendor/katex ./static/vendor/katex
COPY static/vendor/openpgp ./static/vendor/openpgp
COPY config/language.yaml ./config/
RUN python -m compileall -q website
USER app
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 CMD ["python", "-m", "website", "health"]
ENTRYPOINT ["python", "-u", "-m", "website", "--listen", "0.0.0.0:8070"]
