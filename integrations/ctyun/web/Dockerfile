FROM nginx:1.27.5-alpine
COPY default.conf.template /etc/nginx/templates/
COPY proxy.html proxy.js bridge.js index.html 50x.html /usr/share/nginx/html/
COPY assets /usr/share/nginx/html/assets
COPY clouds /usr/share/nginx/html/clouds
