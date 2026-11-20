FROM docker:29-cli@sha256:34507eb5069d8be82c95dd3b6987d4250fd5fee49b82e2509b7d7a7030740d6d AS cli
FROM filquora-service:dev
COPY --from=cli /usr/local/bin/docker /usr/local/bin/docker
USER root
CMD ["python","-m","filquora_worker.launcher"]
