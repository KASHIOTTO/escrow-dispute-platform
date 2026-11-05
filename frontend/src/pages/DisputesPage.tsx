import { RaiseDisputeUI } from '../components/RaiseDisputeUI'
import { ViewDisputeStatus } from '../components/ViewDisputeStatus'

export function DisputesPage() {
    return (
        <div>
            <section className="panel">
                <RaiseDisputeUI/>
            </section><p/>

            <section className="panel">
                {/* TODO: Implement viewing dispute status*/}
                <ViewDisputeStatus/>
            </section>

        </div>
    )
}
