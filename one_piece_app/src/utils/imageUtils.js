const PLACEHOLDER = 'https://placehold.co/150?text=No+Image';

export function getCardFilename(url) {
  return typeof url === 'string' ? url.split(/[?#]/, 1)[0].split('/').pop() : '';
}

// The price index is keyed by the full filename stem, including every print suffix.
export function getImageCode(url) {
  return getCardFilename(url).replace(/\.[^.]+$/, '');
}

export function getProxiedImageUrl(pictureUrl) {
  if (!pictureUrl || typeof pictureUrl !== 'string') return PLACEHOLDER;
  // Let a failed proxy request reach onError so the exact local print is tried first.
  return `https://wsrv.nl/?url=${encodeURIComponent(pictureUrl.split('?')[0])}&output=webp`;
}

export function getProxiedImageSrcset(pictureUrl) {
  if (!pictureUrl || typeof pictureUrl !== 'string') return '';
  const encodedUrl = encodeURIComponent(pictureUrl.split('?')[0]);
  return [
    `https://wsrv.nl/?url=${encodedUrl}&output=webp&w=150 150w`,
    `https://wsrv.nl/?url=${encodedUrl}&output=webp&w=300 300w`,
    `https://wsrv.nl/?url=${encodedUrl}&output=webp&w=600 600w`,
  ].join(', ');
}

export function getLocalImageUrl(cardId) {
  return `${process.env.PUBLIC_URL}/images/cards/${cardId}`;
}

export function tryNextCardImage(img, item, cardrushImage) {
  // Changing src alone has no effect when the responsive srcset still wins.
  img.removeAttribute('srcset');
  if (img.src.startsWith('https://wsrv.nl/')) {
    img.src = getLocalImageUrl(item.cardId);
  } else if (cardrushImage && img.getAttribute('src') === getLocalImageUrl(item.cardId)) {
    img.src = cardrushImage;
  } else if (!img.src.startsWith('https://images.weserv.nl/') && img.src !== PLACEHOLDER) {
    const encodedUrl = encodeURIComponent(item.Picture.split('?')[0]);
    img.src = `https://images.weserv.nl/?url=${encodedUrl}&output=webp&default=${PLACEHOLDER}`;
  } else if (img.src !== PLACEHOLDER) {
    img.src = PLACEHOLDER;
  }
}
