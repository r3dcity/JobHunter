import type { AnchorHTMLAttributes, ButtonHTMLAttributes, ReactNode } from "react";

export type CyberButtonVariant = "primary" | "secondary" | "danger";
export type CyberButtonSize = "xs" | "sm" | "md";

interface BaseProps {
  variant?: CyberButtonVariant;
  size?: CyberButtonSize;
  active?: boolean;
  glitch?: boolean;
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
}

type ButtonProps = BaseProps &
  ButtonHTMLAttributes<HTMLButtonElement> & {
    href?: undefined;
  };

type LinkProps = BaseProps &
  AnchorHTMLAttributes<HTMLAnchorElement> & {
    href: string;
  };

export type CyberButtonProps = ButtonProps | LinkProps;

const VARIANT_FRAME: Record<CyberButtonVariant, { idle: string; active: string }> = {
  primary: {
    idle: "bg-[#00f0ff]/55 hover:bg-[#00f0ff]",
    active: "bg-[#00f0ff]",
  },
  secondary: {
    idle: "bg-white/14 hover:bg-[#00f0ff]/60",
    active: "bg-[#00f0ff]/85",
  },
  danger: {
    idle: "bg-[#ff003c]/60 hover:bg-[#ff003c]",
    active: "bg-[#ff003c]",
  },
};

const VARIANT_INNER: Record<CyberButtonVariant, { idle: string; active: string }> = {
  primary: {
    idle: "bg-[#00f0ff]/12 text-[#00f0ff] hover:bg-[#00f0ff]/22 hover:text-[#e6edf3]",
    active: "bg-[#00f0ff]/24 text-[#e6edf3]",
  },
  secondary: {
    idle: "bg-[#0d1017] text-[#c9d1d9] hover:bg-[#141923] hover:text-[#e6edf3]",
    active: "bg-[#00f0ff]/14 text-[#00f0ff]",
  },
  danger: {
    idle: "bg-[#ff003c]/12 text-[#ff5c82] hover:bg-[#ff003c]/22 hover:text-[#ffd6df]",
    active: "bg-[#ff003c]/25 text-[#ffd6df]",
  },
};

const SIZE_CLASSES: Record<CyberButtonSize, string> = {
  xs: "px-2.5 py-1 text-[11px] gap-1.5",
  sm: "px-3 py-1.5 text-xs gap-1.5",
  md: "px-4 py-2 text-xs gap-2",
};

export function CyberButton(props: CyberButtonProps) {
  const {
    variant = "secondary",
    size = "sm",
    active = false,
    glitch = false,
    icon,
    children,
    className = "",
    ...rest
  } = props;

  const frameClass = `inline-flex p-px cyber-chamfer-sm transition-mech ${
    active ? VARIANT_FRAME[variant].active : VARIANT_FRAME[variant].idle
  } ${className}`;

  const innerClass = `inline-flex items-center justify-center w-full cyber-chamfer-sm font-mono uppercase tracking-wider font-medium cursor-pointer transition-mech focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#00f0ff] ${
    SIZE_CLASSES[size]
  } ${active ? VARIANT_INNER[variant].active : VARIANT_INNER[variant].idle} ${
    glitch ? "cyber-glitch-hover" : ""
  }`;

  if ("href" in props && props.href) {
    const anchorRest = rest as AnchorHTMLAttributes<HTMLAnchorElement>;
    return (
      <span className={frameClass}>
        <a className={innerClass} {...anchorRest}>
          {icon && (
            <span className="shrink-0" aria-hidden="true">
              {icon}
            </span>
          )}
          <span>{children}</span>
        </a>
      </span>
    );
  }

  const buttonRest = rest as ButtonHTMLAttributes<HTMLButtonElement>;
  return (
    <span className={frameClass}>
      <button type={buttonRest.type ?? "button"} className={innerClass} {...buttonRest}>
        {icon && (
          <span className="shrink-0" aria-hidden="true">
            {icon}
          </span>
        )}
        <span>{children}</span>
      </button>
    </span>
  );
}
