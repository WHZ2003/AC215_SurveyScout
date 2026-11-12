/** @type {import('next').NextConfig} */
const nextConfig = {
  // A self-contained server in .next/standalone: the image ships only what runs (L04)
  output: "standalone",
  reactStrictMode: true,
  async rewrites() {
    const upstream = process.env.API_INTERNAL_URL;
    return upstream
      ? [{ source: "/api/:path*", destination: `${upstream}/api/:path*` }]
      : [];
  },
};

module.exports = nextConfig;
