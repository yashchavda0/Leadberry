export default function PageLoader({ label = "Loading" }: { label?: string }) {
  return <div className="pl-root" role="status" aria-live="polite" aria-label={label}>
    <div className="pl-box">
      <img className="pl-mark" src="/brand-mark.svg" width="48" height="48" alt="" />
      <span className="pl-name">LeadBerry</span>
      <span className="pl-label">{label}</span>
      <span className="pl-track" aria-hidden="true"><span className="pl-bar" /></span>
    </div>
  </div>;
}
