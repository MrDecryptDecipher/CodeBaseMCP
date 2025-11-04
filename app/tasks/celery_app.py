import os
from celery import Celery
from celery.signals import worker_ready, worker_shutdown, worker_init
import logging

from app.config.settings import settings

# Configure logging
logger = logging.getLogger(__name__)

# Create the Celery app
celery_app = Celery(
    'mcp_tasks',
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=[
        'app.tasks.indexer_tasks',
        'app.tasks.analysis_tasks',
        'app.tasks.search_tasks',
        'app.tasks.maintenance_tasks'
    ]
)

# Configure Celery
celery_app.conf.update(
    task_serializer='msgpack',
    accept_content=['msgpack', 'json'],
    result_serializer='msgpack',
    timezone='UTC',
    enable_utc=True,
    worker_prefetch_multiplier=4,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_time_limit=3600,  # 1 hour
    task_soft_time_limit=3000,  # 50 minutes
    worker_max_tasks_per_child=1000,
    result_expires=86400,  # 1 day
    broker_transport_options={'visibility_timeout': 43200},  # 12 hours
    worker_concurrency=settings.INDEXER_WORKER_COUNT,
    worker_hijack_root_logger=False,
    worker_log_format='[%(asctime)s: %(levelname)s/%(processName)s] %(message)s',
)

# Define task queues
celery_app.conf.task_queues = {
    'indexing': {'exchange': 'indexing', 'routing_key': 'indexing'},
    'analysis': {'exchange': 'analysis', 'routing_key': 'analysis'},
    'search': {'exchange': 'search', 'routing_key': 'search'},
    'maintenance': {'exchange': 'maintenance', 'routing_key': 'maintenance'},
}

celery_app.conf.task_routes = {
    'app.tasks.indexer_tasks.*': {'queue': 'indexing'},
    'app.tasks.analysis_tasks.*': {'queue': 'analysis'},
    'app.tasks.search_tasks.*': {'queue': 'search'},
    'app.tasks.maintenance_tasks.*': {'queue': 'maintenance'},
}

# Signals
@worker_ready.connect
def worker_ready_handler(**kwargs):
    logger.info("Celery worker is ready.")

@worker_shutdown.connect
def worker_shutdown_handler(**kwargs):
    logger.info("Celery worker is shutting down.")

@worker_init.connect
def worker_init_handler(**kwargs):
    logger.info("Initializing Celery worker...")

if __name__ == '__main__':
    celery_app.start()
