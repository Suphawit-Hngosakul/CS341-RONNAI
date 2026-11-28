import { defineConfig } from "vite";

// base: "./" ให้ใช้ได้ทั้งบน S3 website และเปิดจากโฟลเดอร์ย่อย
export default defineConfig({
  base: "./",
  build: {
    chunkSizeWarningLimit: 1500,
    rollupOptions: {
      output: { manualChunks: { maplibre: ["maplibre-gl"], echarts: ["echarts/core"] } },
    },
  },
});
