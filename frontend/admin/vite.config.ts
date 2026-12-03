import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 개발 중에는 /api 요청을 Spring Boot(기본 8080, API_TARGET으로 바꿈)로 넘긴다. 운영은 Nginx가 같은 주소에서 /api를 넘김
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": process.env.API_TARGET ?? "http://localhost:8080" } },
});
