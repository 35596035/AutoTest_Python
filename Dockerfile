# Keep the Python package version aligned with the preinstalled browsers.
ARG PLAYWRIGHT_VERSION=1.64.0
FROM mcr.microsoft.com/playwright/python:v${PLAYWRIGHT_VERSION}-noble
ARG PLAYWRIGHT_VERSION

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends fonts-noto-cjk novnc openbox tzdata websockify x11vnc xvfb \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-web.txt ./
RUN python -m pip install --no-cache-dir -r requirements-web.txt "playwright==${PLAYWRIGHT_VERSION}" \
    && install -d -o pwuser -g pwuser /app/screenshots \
    && install -d -m 1777 /tmp/.X11-unix

COPY main.py dam_spec.py load_env.py web_app.py ./
COPY templates/ templates/
COPY static/ static/
COPY docker/start.sh /usr/local/bin/start-dam
RUN sed -i 's/\r$//' /usr/local/bin/start-dam && chmod 755 /usr/local/bin/start-dam

ENV HOME=/home/pwuser \
    DAM_BROWSER_CHANNEL="" \
    DAM_BROWSER_VIEW_URL="http://127.0.0.1:6080/vnc.html?autoconnect=true&resize=scale" \
    PYTHONDONTWRITEBYTECODE=1
USER pwuser
EXPOSE 8765 6080
ENTRYPOINT ["/usr/local/bin/start-dam"]
