FROM python:3.12-slim
WORKDIR /app
COPY . .
EXPOSE 8090
USER 1000
CMD ["python", "-m", "http.server", "8090"]
