import { useCallback, useState } from 'react'
import { AppealDisputeUI } from '../components/AppealDisputeUI'
import { RaiseDisputeUI } from '../components/RaiseDisputeUI'
import { ViewDisputeList } from '../components/ViewDisputeList'

export function DisputesPage() {
    const [disputeListVersion, setDisputeListVersion] = useState(0)
    const refreshDisputes = useCallback(() => {
        setDisputeListVersion((version) => version + 1)
    }, [])

    return (
        <div>
            <RaiseDisputeUI onDisputeRaised={refreshDisputes}/><p/>
            <AppealDisputeUI/><p/>
            <section className="panel">
                <ViewDisputeList refreshKey={disputeListVersion}/>
            </section>
        </div>
    )
}
