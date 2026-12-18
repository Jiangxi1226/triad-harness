export function BrandMark({ size = 24 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg" aria-label="Triad">
      <defs>
        <linearGradient id="brand-triangle" x1="6" y1="42" x2="42" y2="6" gradientUnits="userSpaceOnUse">
          <stop stopColor="#ffffff" />
          <stop offset="0.52" stopColor="#e2e8f0" />
          <stop offset="1" stopColor="#94a3b8" />
        </linearGradient>
      </defs>
      <path d="M24 6.6 41.6 36.6a3.4 3.4 0 0 1-2.9 5.1H9.3a3.4 3.4 0 0 1-2.9-5.1L24 6.6Z" stroke="url(#brand-triangle)" strokeWidth="3.2" strokeLinejoin="round" />
      <path d="M24 16.6 33.4 32.9H14.6L24 16.6Z" stroke="url(#brand-triangle)" strokeWidth="2.2" strokeLinejoin="round" opacity="0.86" />
      <circle cx="24" cy="29.2" r="3" fill="url(#brand-triangle)" />
      <circle cx="24" cy="10.4" r="2.1" fill="url(#brand-triangle)" opacity="0.9" />
    </svg>
  );
}
