# What makes the posts: Python with the drawing and video libraries, and
# rclone to put the finished posts in Google Drive. Nothing of the app is
# copied in: the checkout is mounted when it runs (deploy/run_posts.sh).
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends rclone ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pillow numpy pandas imageio-ffmpeg fonttools tzdata
WORKDIR /opt/priorline
