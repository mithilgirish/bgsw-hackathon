FROM python:3.11-slim
WORKDIR /srv/logpulse
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY contracts ./contracts
COPY scripts ./scripts
COPY tests ./tests
RUN useradd --create-home logpulse && mkdir -p data && chown -R logpulse data app/ml/models
USER logpulse
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
