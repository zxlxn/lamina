interface QuarterRestLogoProps {
  size?: number;
  className?: string;
}

export function QuarterRestLogo({
  size = 30,
  className,
}: QuarterRestLogoProps) {
  return (
    <img
      src="/lamina-logo.png"
      alt=""
      width={size}
      height={size}
      aria-hidden="true"
      draggable={false}
      decoding="async"
      className={className ? `brand-logo-img ${className}` : "brand-logo-img"}
    />
  );
}
