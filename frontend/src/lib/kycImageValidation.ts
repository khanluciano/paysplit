export const MAX_KYC_IMAGE_SIZE_BYTES = 5 * 1024 * 1024;

const ALLOWED_KYC_IMAGE_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp']);

export function getKycImageValidationError(file: Pick<File, 'type' | 'size'>): string | null {
  if (!ALLOWED_KYC_IMAGE_TYPES.has(file.type)) {
    return 'Choose a JPG, PNG, or WebP image.';
  }
  if (file.size > MAX_KYC_IMAGE_SIZE_BYTES) {
    return 'Choose an image smaller than 5 MB.';
  }
  return null;
}
