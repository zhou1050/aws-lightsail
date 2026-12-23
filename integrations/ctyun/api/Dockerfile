FROM node:22.23.3-alpine
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=optional --ignore-scripts --no-audit --no-fund
COPY dist ./dist
COPY migrations ./migrations
COPY prepare.mjs routes.mjs proxy.mjs ./
RUN node prepare.mjs
USER node
CMD ["node", "dist/runtime.js"]
