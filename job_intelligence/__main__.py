import uvicorn

from job_intelligence.config import get_settings

settings = get_settings()
uvicorn.run("job_intelligence.main:app", host=settings.bind_host, port=settings.bind_port)

