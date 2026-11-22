FROM node:22-alpine

WORKDIR /app

# Copy dependency manifests first for build layer caching
COPY package.json package-lock.json ./

# Clean installation matching package-lock.json
RUN npm ci

# Copy application source code
COPY . .

EXPOSE 5173

# Start Vite dev server on 0.0.0.0 for container accessibility
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
