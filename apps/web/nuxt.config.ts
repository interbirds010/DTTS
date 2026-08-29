import tailwindcss from '@tailwindcss/vite'

export default defineNuxtConfig({
  compatibilityDate: '2025-07-15',
  devtools: { enabled: true },
  modules: ['@pinia/nuxt'],
  css: ['~/assets/css/main.css'],
  vite: {
    plugins: [tailwindcss()],
  },
  runtimeConfig: {
    aiServerUrl: process.env.AI_SERVER_URL || 'http://127.0.0.1:8001',
    audioStorageDir: process.env.AUDIO_STORAGE_DIR || '../../storage/audio',
    pronunciationDataDir: process.env.PRONUNCIATION_DATA_DIR || '../../services/ai/data/pronunciation',
    licenseRootDir: process.env.LICENSE_ROOT_DIR || '../..',
    public: {
      appVersion: process.env.DTTS_APP_VERSION || process.env.npm_package_version || '0.1.0',
    },
  },
  typescript: {
    strict: true,
    typeCheck: true,
  },
  app: {
    head: {
      htmlAttrs: { lang: 'ko' },
      title: 'DTTS Studio',
      meta: [
        {
          name: 'description',
          content: '문장마다 목소리, 감정, 속도와 쉼을 조절하는 로컬 AI 음성 편집기',
        },
        { name: 'theme-color', content: '#f3f5f8' },
      ],
    },
  },
})
