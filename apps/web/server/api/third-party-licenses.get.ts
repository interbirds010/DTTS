import { resolve } from 'node:path'

import { loadThirdPartyLicenseBundle } from '../utils/third-party-notices'

export default defineEventHandler(async () => {
  const config = useRuntimeConfig()
  const rootDir = resolve(process.cwd(), config.licenseRootDir)

  try {
    const bundle = await loadThirdPartyLicenseBundle(rootDir)
    return {
      app_version: config.public.appVersion,
      ...bundle,
    }
  }
  catch (error) {
    console.error('외부 라이선스 고지 파일을 읽지 못했습니다.', error)
    throw createError({
      statusCode: 500,
      statusMessage: '오픈소스 및 데이터 라이선스 고지를 불러오지 못했습니다.',
    })
  }
})
