import { Link } from 'react-router-dom';

/** Official transparent gold-and-navy Lion BI lockup for light surfaces. */
export function LionBrand({ compact = false, showSubtitle = true }: { compact?: boolean; showSubtitle?: boolean }) {
  return (
    <Link to="/" className="lionbi-brand min-w-0" aria-label="Lion BI home">
      {!compact && showSubtitle ? (
        <img
          src="/brand/lion-bi-official.webp"
          alt=""
          aria-hidden="true"
          draggable={false}
          width={870}
          height={362}
          className="block h-auto w-full max-w-[200px] object-contain"
        />
      ) : (
        <>
          <img
            src="/brand/lion-bi-official-icon.webp"
            alt=""
            aria-hidden="true"
            draggable={false}
            width={220}
            height={220}
            className="lionbi-brand__mark object-contain"
          />
          {!compact && <span className="lionbi-brand__name">LION <b>BI</b></span>}
        </>
      )}
    </Link>
  );
}
