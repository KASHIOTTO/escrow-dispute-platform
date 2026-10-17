FROM node:20-alpine

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm install

COPY . .

EXPOSE 5173
# Dev server with HMR; docker-compose bind-mounts ./frontend over /app for live reload.
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
