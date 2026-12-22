FROM docker.io/library/postgres@sha256:84962f84a57fd2e6333de040999ad81cb6497e10bbf428579955fec06c5db325 AS database-files
RUN test -x /usr/local/bin/gosu && rm /usr/local/bin/gosu
FROM scratch
COPY --from=database-files / /
ENV PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ENV LANG="en_US.utf8"
ENV PG_MAJOR="17"
ENV PG_VERSION="17.12"
ENV PG_SHA256="9cf136a703d8ee2f83465c43be4e9e8e7930c82b0bfba13be7e2537be769ac55"
ENV DOCKER_PG_LLVM_DEPS="llvm22-dev 		clang22"
ENV PGDATA="/var/lib/postgresql/data"
# Docker copies this user-owned subdirectory into a new named volume.
RUN mkdir -p /var/lib/postgresql/data/pgdata && chown 70:70 /var/lib/postgresql/data/pgdata && chmod 0700 /var/lib/postgresql/data/pgdata
WORKDIR /
VOLUME ["/var/lib/postgresql/data"]
EXPOSE 5432/tcp
STOPSIGNAL SIGINT
USER 70:70
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["postgres"]
