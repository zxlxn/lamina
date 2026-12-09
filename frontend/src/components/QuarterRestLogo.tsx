import { useId } from "react";

interface QuarterRestLogoProps {
  size?: number;
}

export function QuarterRestLogo({ size = 26 }: QuarterRestLogoProps) {
  const gradientId = useId();

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 64 64"
      fill="none"
      aria-hidden="true"
    >
      <defs>
        <linearGradient
          id={gradientId}
          x1="16"
          y1="8"
          x2="48"
          y2="56"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="#6CE5D6" />
          <stop offset="52%" stopColor="#8EB8F6" />
          <stop offset="100%" stopColor="#AAB6F8" />
        </linearGradient>
      </defs>
      <path
        d="M27.5 8.5L39.5 21.5L26.5 32.5C29.8 35.4 33.4 38.6 38.5 41.2C33.4 41.6 29.8 43.8 29.4 47.2C29.0 50.8 32.2 53.6 37.5 55.5C27.2 54.4 20.5 49.0 21.2 43.0C21.7 38.8 25.4 35.8 30.8 34.8L22.5 26.2L33.2 17.5L24.5 11.2L27.5 8.5Z"
        fill={`url(#${gradientId})`}
      />
    </svg>
  );
}
