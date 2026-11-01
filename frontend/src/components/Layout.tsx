import { NavLink, Outlet } from "react-router-dom"
import { env } from "../config/env"
import { WalletBar } from "./WalletBar"

const links = [
    {to: '/', label: 'Home', end: true},
    {to: '/dashboard', label: 'Dashboard'},
    {to: '/agreements', label: 'Agreements'},
    {to: '/disputes', label: 'Disputes'},
    {to: '/juror', label: 'Juror'}
]

export function Layout() {
    return(
        <main className="app">
            <header className="app__header">
                <div>
                    <h1>Milestone Escrow</h1>
                    <p className="muted">
                        {env.chain.name} · contract <code>{env.escrowAddress}</code>
                    </p>
                </div>
                <WalletBar />
            </header>

            <nav className="nav">
                {links.map((l) => (
                    <NavLink key={l.to} to={l.to} end={l.end} className={({isActive}) => (isActive ? 'active' : '')}>
                        {l.label}
                    </NavLink>
                ))}
            </nav>

            {env.configErrors.length > 0 ? (
                <div className="status status--error" role="alert">
                    <p>Fix frontend .env configuration before continuing.</p>
                    <ul>
                        {env.configErrors.map((m) => (
                            <li key={m}>{m}</li>
                        ))}
                    </ul>
                </div>
                ) : (
                    <Outlet />
                )}
        </main>
    )
}