#!/bin/bash

set -e

# Default configuration
HOST="0.0.0.0"
PORT=8000
MODE="server" # server, worker, all, or help
WORKER_CONCURRENCY=4
REDIS_PORT=6379

# Create necessary directories
mkdir -p data
mkdir -p logs
mkdir -p data/tree-sitter-libs
mkdir -p data/vector_index

# Parse command line arguments
while [[ $# -gt 0 ]]; do
    key="$1"
    case $key in
        -m|--mode)
            MODE="$2"
            shift
            shift
            ;;
        -h|--host)
            HOST="$2"
            shift
            shift
            ;;
        -p|--port)
            PORT="$2"
            shift
            shift
            ;;
        -c|--concurrency)
            WORKER_CONCURRENCY="$2"
            shift
            shift
            ;;
        --help)
            MODE="help"
            shift
            ;;
        *)
            echo "Unknown option: $1"
            MODE="help"
            shift
            ;;
    esac
done

# Check if virtual environment exists
if [ -d "venv" ]; then
    source venv/bin/activate
fi

# Check if Redis is installed
if ! command -v redis-server &> /dev/null; then
    echo "Warning: Redis is not installed. Vector search and caching features will be disabled."
    echo "To install Redis: sudo apt-get install redis-server"
fi

# Helper function to start Redis if needed
start_redis() {
    if command -v redis-server &> /dev/null; then
        # Check if Redis is already running
        if ! pgrep -x "redis-server" > /dev/null; then
            echo "Starting Redis server..."
            redis-server --port $REDIS_PORT --daemonize yes
            sleep 1
            echo "Redis server started on port $REDIS_PORT"
        else
            echo "Redis server is already running"
        fi
    fi
}

# Helper function to start Celery worker
start_worker() {
    echo "Starting Celery worker with concurrency $WORKER_CONCURRENCY..."
    celery -A app.tasks.celery_app worker \
        --loglevel=INFO \
        --concurrency=$WORKER_CONCURRENCY \
        --queues=indexing,analysis,search,maintenance \
        --logfile=logs/celery.log \
        --detach
    echo "Celery worker started"
}

# Helper function to start API server
start_server() {
    echo "Starting MCP API server on $HOST:$PORT..."
    uvicorn app.main:app --host $HOST --port $PORT --reload
}

# Display help message
show_help() {
    echo "Enhanced Codebase MCP (Meta Content Provider) - Run Script"
    echo ""
    echo "Usage: ./run.sh [options]"
    echo ""
    echo "Options:"
    echo "  -m, --mode MODE       Run mode: 'server', 'worker', 'all', or 'help' (default: server)"
    echo "  -h, --host HOST       API server host (default: 0.0.0.0)"
    echo "  -p, --port PORT       API server port (default: 8000)"
    echo "  -c, --concurrency N   Worker concurrency (default: 4)"
    echo "  --help                Show this help message"
    echo ""
    echo "Examples:"
    echo "  ./run.sh                    # Start API server only"
    echo "  ./run.sh -m worker          # Start Celery worker only"
    echo "  ./run.sh -m all             # Start Redis, Celery worker, and API server"
    echo "  ./run.sh -p 8080            # Start API server on port 8080"
    echo ""
}

# Run in the specified mode
case $MODE in
    "server")
        start_redis
        start_server
        ;;
    "worker")
        start_redis
        start_worker
        ;;
    "all")
        start_redis
        start_worker
        start_server
        ;;
    "help")
        show_help
        ;;
    *)
        echo "Unknown mode: $MODE"
        show_help
        exit 1
        ;;
esac
