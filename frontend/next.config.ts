import type { NextConfig } from "next";

// The FastAPI backend. The browser only ever talks to this Next.js app, which
// forwards /api/* there, so the backend needs no CORS setup.
const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backendUrl}/api/:path*` }];
  },
  // Keep Next's dev badge away from the sidebar's account section.
  devIndicators: { position: "bottom-right" },
  cacheComponents: true,
  partialPrefetching: true,
  experimental: {
    // Every screen depends on the signed-in user, known only in the browser, so
    // pages can't render on the server: check instant navigation only where a
    // page opts in with `export const instant`.
    instantInsights: { validationLevel: "manual-warning" },
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
