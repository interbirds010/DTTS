const customVoiceIdPattern = /^custom-(?:(?:trained|zero-shot)-)?[a-f0-9]{12}$/

export function isCustomVoiceId(value: string): boolean {
  return customVoiceIdPattern.test(value)
}
