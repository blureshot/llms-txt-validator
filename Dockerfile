FROM python:3.12-slim
LABEL org.opencontainers.image.source="https://github.com/blureshot/llms-txt-validator" \
      org.opencontainers.image.description="Validate llms.txt and llms-full.txt files against the llmstxt.org format" \
      org.opencontainers.image.licenses="MIT"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY llms_txt_validator.py LICENSE /app/
RUN useradd --create-home --uid 10001 app
USER app
WORKDIR /work
ENTRYPOINT ["python", "/app/llms_txt_validator.py"]
CMD ["--help"]
