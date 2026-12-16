import { Mail } from "lucide-react";
import { providerLabel } from "../lib/verdict.js";

const GOOGLE = (
  <svg viewBox="0 0 24 24" className="size-3.5" aria-hidden="true">
    <path fill="#4285F4" d="M23 12.3c0-.8-.1-1.6-.2-2.3H12v4.500h6.200a5.300 5.300 0 0 1-2.300 3.500v2.900h3.700c2.200-2 3.400-5 3.400-8.600z" />
    <path fill="#34A853" d="M12 23.500c3.100 0 5.700-1 7.600-2.800l-3.700-2.900a7 7 0 0 1-10.400-3.600H1.700v3A11.500 11.500 0 0 0 12 23.500z" />
    <path fill="#FBBC05" d="M5.500 14.200a6.900 6.900 0 0 1 0-4.400v-3H1.700a11.500 11.500 0 0 0 0 10.400z" />
    <path fill="#EA4335" d="M12 5.100c1.700 0 3.200.6 4.400 1.700l3.300-3.300A11.500 11.500 0 0 0 1.700 6.800l3.800 3A6.900 6.900 0 0 1 12 5.100z" />
  </svg>
);
const MICROSOFT = (
  <svg viewBox="0 0 24 24" className="size-3.5" aria-hidden="true">
    <path fill="#F25022" d="M2 2h9.500v9.500H2z" /><path fill="#7FBA00" d="M12.500 2H22v9.500h-9.500z" />
    <path fill="#00A4EF" d="M2 12.500h9.500V22H2z" /><path fill="#FFB900" d="M12.500 12.500H22V22h-9.500z" />
  </svg>
);
const MARK = { google: GOOGLE, microsoft365: MICROSOFT, outlook_consumer: MICROSOFT };

export function ProviderMark({ provider }) {
  return (
    <span className="inline-flex size-4 shrink-0 items-center justify-center" title={provider ? `Mail provider: ${providerLabel(provider)}` : undefined}>
      {provider && (MARK[provider] || <Mail className="size-3.5 text-muted" aria-hidden="true" />)}
    </span>
  );
}

export const initials = name => (name || "").trim().split(/\s+/).slice(0, 2).map(part => [...part][0]).join("").toUpperCase() || "?";
export const Initials = ({ name }) => <span aria-hidden="true" className="inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-raised text-[10px] font-semibold text-muted group-hover:bg-line">{initials(name)}</span>;
