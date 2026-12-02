/**
 * VirtualList — fixed-height rows, renders only what's visible (+ overscan).
 * Results can be thousands of rows; FUK uses no list library, so neither do we.
 */
import { forwardRef, useImperativeHandle, useRef, useState, useEffect } from 'react';

const VirtualList = forwardRef(function VirtualList(
  { items, rowHeight, renderRow, overscan = 8, className = '' }, ref,
) {
  const boxRef = useRef(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [height, setHeight] = useState(600);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return undefined;
    const ro = new ResizeObserver(() => setHeight(el.clientHeight));
    ro.observe(el);
    setHeight(el.clientHeight);
    return () => ro.disconnect();
  }, []);

  useImperativeHandle(ref, () => ({
    scrollToIndex(i) {
      const el = boxRef.current;
      if (!el) return;
      const top = i * rowHeight;
      if (top < el.scrollTop) el.scrollTop = top;
      else if (top + rowHeight > el.scrollTop + el.clientHeight) {
        el.scrollTop = top + rowHeight - el.clientHeight;
      }
    },
    scrollToTop() { if (boxRef.current) boxRef.current.scrollTop = 0; },
  }), [rowHeight]);

  const first = Math.max(0, Math.floor(scrollTop / rowHeight) - overscan);
  const last = Math.min(items.length, Math.ceil((scrollTop + height) / rowHeight) + overscan);
  const rows = [];
  for (let i = first; i < last; i++) rows.push(renderRow(items[i], i));

  return (
    <div ref={boxRef} className={`dm-vlist ${className}`} onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}>
      <div style={{ height: items.length * rowHeight, position: 'relative' }}>
        <div style={{ position: 'absolute', top: first * rowHeight, left: 0, right: 0 }}>
          {rows}
        </div>
      </div>
    </div>
  );
});

export default VirtualList;
