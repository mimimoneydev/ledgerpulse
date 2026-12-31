import type { NextConfig } from "next";

// NEXT_EXPORT=1 builds a fully static bundle (out/) that the FastAPI backend serves on the same origin
const isStaticExport = process.env.NEXT_EXPORT === "1";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  distDir: process.env.NEXT_DIST_DIR || ".next",
  ...(isStaticExport ? { output: "export" as const, images: { unoptimized: true } } : {}),
  webpack: (config) => {
    config.cache = false;
    return config;
  },
  experimental: {
    webpackBuildWorker: false,
    cpus: 2,
  },
  ...(isStaticExport
    ? {}
    : {
        async rewrites() {
          const backendUrl = process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8000";
          return [
            {
              source: "/api/:path*",
              destination: `${backendUrl}/api/:path*`,
            },
          ];
        },
      }),
};

export default nextConfig;
