export const digestReference = /^[A-Za-z0-9][A-Za-z0-9._:/-]*@sha256:[a-f0-9]{64}$/;

export function imageReference(observed, declared = '') {
    const actual = String(observed ?? '').replace(/^(docker-pullable|docker|containerd):\/\//, '');
    if (digestReference.test(actual)) return actual;
    if (/^sha256:[a-f0-9]{64}$/.test(actual) && digestReference.test(declared) && declared.endsWith(`@${actual}`)) return declared;
    return null;
}

export function kubernetesInventory(pods, nodes) {
    const deployments = [];
    for (const pod of pods.items ?? []) {
        const specification = [...(pod.spec?.containers ?? []), ...(pod.spec?.initContainers ?? []), ...(pod.spec?.ephemeralContainers ?? [])];
        const statuses = [...(pod.status?.containerStatuses ?? []), ...(pod.status?.initContainerStatuses ?? []), ...(pod.status?.ephemeralContainerStatuses ?? [])];
        for (const container of statuses.filter(item => item.state?.running)) {
            const declared = specification.find(item => item.name === container.name)?.image ?? '';
            deployments.push({
                assetId: `kubernetes:${pod.metadata.namespace}:${pod.metadata.name}:${container.name}`,
                kind: 'container', runtime: 'kubernetes', namespace: pod.metadata.namespace,
                workload: pod.metadata.name, container: container.name, node: pod.spec.nodeName,
                declaredImage: declared, runtimeImageId: container.imageID,
                scanReference: imageReference(container.imageID, declared),
                evidence: 'running-container-status',
            });
        }
    }
    const platforms = (nodes.items ?? []).map(node => {
        const info = node.status?.nodeInfo ?? {};
        return {
            assetId: `kubernetes-node:${node.metadata.name}`, kind: 'platform',
            name: node.metadata.name, os: info.osImage, kernel: info.kernelVersion,
            kubernetes: info.kubeletVersion, containerRuntime: info.containerRuntimeVersion,
            architecture: info.architecture, evidence: 'kubernetes-node-status',
            cpe: null, identityStatus: 'not-mapped',
        };
    });
    return { deployments, platforms };
}

export function groupImages(deployments) {
    const images = new Map();
    for (const deployment of deployments) {
        if (!deployment.scanReference) continue;
        const identity = deployment.scanReference.split('@')[1];
        if (!images.has(identity)) images.set(identity, { digest: identity, reference: deployment.scanReference, assetIds: [] });
        images.get(identity).assetIds.push(deployment.assetId);
    }
    return [...images.values()].sort((left, right) => left.digest.localeCompare(right.digest));
}
