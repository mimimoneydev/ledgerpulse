FROM node:22-slim

WORKDIR /app
ENV NODE_OPTIONS=""

COPY package.json package-lock.json* ./
RUN npm install --no-audit --no-fund

COPY hardhat.config.ts tsconfig.json ./
COPY contracts ./contracts
COPY scripts ./scripts
COPY test ./test
RUN npx hardhat compile

EXPOSE 8545
CMD ["./node_modules/.bin/hardhat", "node", "--hostname", "0.0.0.0", "--port", "8545"]
