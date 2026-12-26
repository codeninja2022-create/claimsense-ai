FROM python:3.12-slim
WORKDIR /app
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt python-dotenv
COPY . .
CMD ["uvicorn", "api.claimsense_api.app:app", "--host", "0.0.0.0", "--port", "8000"]
