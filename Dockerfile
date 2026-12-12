FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY chi ./chi
RUN pip install --no-cache-dir .
COPY data ./data
ENV CHI_HOST=0.0.0.0 CHI_PORT=8000
EXPOSE 8000
# Set CHI_ACCESS_TOKEN (and model credentials) at run time. Mount a volume at /app/var to keep the database.
CMD ["python", "-m", "chi"]
