import type { Summary } from "../api";
import { formatDateTime } from "../format";
import { statusLabel } from "./Funnel";

export function Tiles({ summary }: { summary: Summary }) {
  const notifications = Object.entries(summary.notifications);
  const { pending, next_expiry } = summary.review;
  return (
    <div className="tiles">
      <div className="card">
        <h2>Findings</h2>
        {summary.findings.length === 0 ? (
          <p className="muted">None yet</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">Module</th>
                <th scope="col">Gate</th>
                <th scope="col" className="num">Count</th>
              </tr>
            </thead>
            <tbody>
              {summary.findings.map((f) => (
                <tr key={`${f.check_module}/${f.gate_status}`}>
                  <td>{f.check_module}</td>
                  <td>{f.gate_status}</td>
                  <td className="num">{f.count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <div className="card">
        <h2>Review queue</h2>
        <p className="big">{pending}</p>
        <p className="muted">
          {next_expiry ? `Next expiry ${formatDateTime(next_expiry)}` : "Nothing waiting"}
        </p>
      </div>
      <div className="card">
        <h2>Notifications</h2>
        {notifications.length === 0 ? (
          <p className="muted">None yet</p>
        ) : (
          <ul className="plain">
            {notifications.map(([status, count]) => (
              <li key={status}>
                {statusLabel(status)} <span className="num">{count}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
