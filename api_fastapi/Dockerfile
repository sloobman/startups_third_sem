FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /service

# The service imports the shared cleaner from api/cleaning.py, so the build context
# is the repository root (see docker-compose.yml).
COPY api_fastapi/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY api/cleaning.py /service/api/cleaning.py
COPY api_fastapi/app /service/api_fastapi/app
RUN touch /service/api/__init__.py /service/api_fastapi/__init__.py

EXPOSE 8000
CMD ["uvicorn", "api_fastapi.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
