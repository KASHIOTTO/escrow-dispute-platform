import { Link } from 'react-router-dom'

export function NotFoundPage() {
    return(
        <section className='panel'>
            <h2>Page not found</h2>
            <p>
                <Link to="/">Back to home</Link>
            </p>
        </section>
    )
}