/**
 * Hand-rolled icon set (lucide-style strokes), no icon library — same approach as FUK.
 */
const base = (size) => ({
  width: size, height: size, viewBox: '0 0 24 24', fill: 'none',
  stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round',
});

const make = (paths) => function Icon({ size = 16, className = '', ...rest }) {
  return <svg {...base(size)} className={`dm-icon ${className}`} {...rest}>{paths}</svg>;
};

export const Play = make(<path d="M7 4v16l13-8z" fill="currentColor" stroke="none" />);
export const Pause = make(<><rect x="6" y="4" width="4" height="16" fill="currentColor" stroke="none" /><rect x="14" y="4" width="4" height="16" fill="currentColor" stroke="none" /></>);
export const Search = make(<><circle cx="11" cy="11" r="7" /><path d="m21 21-4.3-4.3" /></>);
export const Folder = make(<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />);
export const Plus = make(<><path d="M12 5v14" /><path d="M5 12h14" /></>);
export const X = make(<><path d="M18 6 6 18" /><path d="m6 6 12 12" /></>);
export const Trash = make(<><path d="M3 6h18" /><path d="M8 6V4h8v2" /><path d="M6 6l1 14h10l1-14" /></>);
export const Refresh = make(<><path d="M21 12a9 9 0 0 1-15.5 6.3L3 16" /><path d="M3 12a9 9 0 0 1 15.5-6.3L21 8" /><path d="M21 3v5h-5" /><path d="M3 21v-5h5" /></>);
export const Database = make(<><ellipse cx="12" cy="5" rx="8" ry="3" /><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5" /><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" /></>);
export const Sparkles = make(<><path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z" /><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z" /></>);
export const Terminal = make(<><path d="m4 17 6-6-6-6" /><path d="M12 19h8" /></>);
export const ChevronRight = make(<path d="m9 18 6-6-6-6" />);
export const ChevronDown = make(<path d="m6 9 6 6 6-6" />);
export const Eye = make(<><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /></>);
export const Similar = make(<><circle cx="8" cy="12" r="5" /><circle cx="16" cy="12" r="5" /></>);
export const Upload = make(<><path d="M12 15V3" /><path d="m7 8 5-5 5 5" /><path d="M20 21H4" /></>);
export const Offline = make(<><path d="m2 2 20 20" /><path d="M8.5 16.5a5 5 0 0 1 7 0" /><path d="M5 12.9a10 10 0 0 1 5.2-2.8" /><path d="M19 12.9a10 10 0 0 0-2.3-1.6" /><circle cx="12" cy="20" r="1" /></>);
export const Square = make(<rect x="6" y="6" width="12" height="12" rx="1" fill="currentColor" stroke="none" />);
export const Heart = make(<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z" />);
export const HeartFilled = make(<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z" fill="currentColor" />);
export const ListMusic = make(<><path d="M3 6h12" /><path d="M3 12h12" /><path d="M3 18h7" /><circle cx="17" cy="18" r="3" /><path d="M20 18V5l2 1" /></>);
export const BookmarkPlus = make(<><path d="M6 3h12v18l-6-4-6 4z" /><path d="M12 7v6" /><path d="M9 10h6" /></>);
export const Check = make(<path d="M5 12l5 5 9-10" />);
export const Pencil = make(<><path d="M4 20h4L19 9l-4-4L4 16z" /><path d="m13 7 4 4" /></>);
export const Repeat = make(<><path d="M17 2l4 4-4 4" /><path d="M3 11V9a3 3 0 0 1 3-3h15" /><path d="M7 22l-4-4 4-4" /><path d="M21 13v2a3 3 0 0 1-3 3H3" /></>);
export const Download = make(<><path d="M12 3v12" /><path d="m7 10 5 5 5-5" /><path d="M4 21h16" /></>);
export const ArrowUp = make(<><path d="M12 19V5" /><path d="m5 12 7-7 7 7" /></>);
export const Home = make(<><path d="M3 11 12 4l9 7" /><path d="M5 10v10h14V10" /></>);
export const Cpu = make(<><rect x="5" y="5" width="14" height="14" rx="2" /><rect x="9" y="9" width="6" height="6" /><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3" /></>);

export function DammitMark({ size = 22 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" className="dm-mark">
      <g stroke="currentColor" strokeWidth="2.8" strokeLinecap="round">
        <path d="M5 13v6" /><path d="M10 9v14" /><path d="M16 4v24" /><path d="M22 10v12" /><path d="M27 14v4" />
      </g>
    </svg>
  );
}
