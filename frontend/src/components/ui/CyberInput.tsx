import type { InputHTMLAttributes, ReactNode } from "react";
import { X } from "lucide-react";

export interface CyberInputProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "onChange"> {
  value: string;
  onChange: (value: string) => void;
  icon?: ReactNode;
  clearable?: boolean;
  containerClassName?: string;
}

export function CyberInput({
  value,
  onChange,
  icon,
  clearable = true,
  containerClassName = "",
  className = "",
  ...rest
}: CyberInputProps) {
  return (
    <div
      className={`p-px cyber-chamfer-sm bg-[#00f0ff]/25 focus-within:bg-[#00f0ff]/80 transition-mech ${containerClassName}`}
    >
      <div className="relative flex items-center cyber-chamfer-sm bg-[#07080d]">
        {icon && (
          <span
            className="pointer-events-none absolute left-3 text-[#8b949e]"
            aria-hidden="true"
          >
            {icon}
          </span>
        )}
        <input
          type="text"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className={`w-full bg-transparent py-1.5 text-xs font-mono text-[#e6edf3] placeholder:text-[#8b949e]/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#00f0ff] ${
            icon ? "pl-8" : "pl-3"
          } ${clearable && value ? "pr-8" : "pr-3"} ${className}`}
          {...rest}
        />
        {clearable && value && (
          <button
            type="button"
            onClick={() => onChange("")}
            aria-label="Clear search"
            className="absolute right-2 p-0.5 text-[#8b949e] hover:text-[#00f0ff] cursor-pointer focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#00f0ff]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    </div>
  );
}
