# Flask + MongoDB on Kubernetes (Minikube)

## 1. Overview

This project deploys a Python Flask REST application and an authenticated MongoDB database on a local Kubernetes cluster. Flask runs with at least two replicas. MongoDB runs as a one-replica StatefulSet and stores its data on a PersistentVolumeClaim. An HPA scales Flask between 2 and 5 replicas when average CPU utilization exceeds the 70% target.

## 2. Architecture

- `flask-app` Deployment: two Flask/Gunicorn pods, scalable by HPA.
- `flask-service`: NodePort service on port `30080` for local access.
- `mongodb` StatefulSet: one MongoDB pod with root authentication enabled.
- `mongodb` ClusterIP service: internal-only database endpoint.
- `mongodb-pv` and `mongodb-pvc`: persistent storage mounted at `/data/db`.
- `mongodb-secret`: credentials and authenticated connection string.

## 3. Prerequisites

Install Docker Desktop, kubectl, Minikube and (optionally) a container registry account. Commands below are written for Windows Command Prompt (CMD), unless stated otherwise.

Check installations:

```cmd
docker --version
kubectl version --client
minikube version
```

## 4. Start Minikube and enable metrics

```cmd
minikube start --driver=docker
minikube addons enable metrics-server
minikube status
```

*(On an 8 GB RAM laptop, cap resources with `minikube start --driver=docker --memory=2200 --cpus=2` to avoid memory pressure.)*

Wait for metrics-server to become ready:

```cmd
kubectl get deployment metrics-server -n kube-system
```

## 5. Build the Flask image

From the project root, point the Docker CLI at Minikube's Docker daemon:

```cmd
minikube docker-env
```

For Windows CMD, execute the environment commands printed by the command above. They typically resemble:

```cmd
@FOR /f "tokens=*" %i IN ('minikube -p minikube docker-env --shell cmd') DO @%i
```

Then build the image:

```cmd
docker build -t flask-mongodb-app:1.0 .\app
```

The image is now available to the Minikube node, so no registry push is needed for this local setup.

> **Note (Minikube with `containerd` runtime):** Newer Minikube versions (tested on v1.39.0 with Kubernetes v1.37.0) default to the `containerd` runtime. If `docker-env` does not work with `containerd`, build on host Docker and load the image directly into Minikube:
>
> ```cmd
> docker build -t flask-mongodb-app:1.0 .\app
> minikube image load flask-mongodb-app:1.0
> minikube image ls | findstr flask-mongodb-app
> ```

### Optional: push to Docker Hub

1. Replace `YOUR_DOCKERHUB_USERNAME` with your Docker Hub username.
2. Build/tag and push:

```cmd
docker login
docker build -t YOUR_DOCKERHUB_USERNAME/flask-mongodb-app:1.0 .\app
docker push YOUR_DOCKERHUB_USERNAME/flask-mongodb-app:1.0
```

3. Update `image:` in `k8s/flask.yaml` to the pushed image name and set `imagePullPolicy: Always`.

## 6. Prepare the persistent volume directory

The PV uses Minikube's node-local `hostPath` `/data/mongodb`. Create it inside the Minikube node:

```cmd
minikube ssh -- "sudo mkdir -p /data/mongodb && sudo chmod 0777 /data/mongodb"
```

This hostPath setup is intended for a single-node local Minikube learning environment. For production or multi-node clusters, use a supported StorageClass/CSI provisioner instead of hostPath.

## 7. Deploy Kubernetes resources

Run these commands from the project root, in this order:

```cmd
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/mongodb-secret.yaml
kubectl apply -f k8s/mongodb-pv-pvc.yaml
kubectl apply -f k8s/mongodb.yaml
kubectl apply -f k8s/flask.yaml
kubectl apply -f k8s/hpa.yaml
```

Check resources:

```cmd
kubectl get pv
kubectl get pvc -n flask-mongo
kubectl get statefulset,pods,deployments,services -n flask-mongo
kubectl get hpa -n flask-mongo
```

Wait for rollout:

```cmd
kubectl rollout status statefulset/mongodb -n flask-mongo
kubectl rollout status deployment/flask-app -n flask-mongo
```

## 8. Access and test the Flask API

Get the Minikube URL:

```cmd
minikube service flask-service -n flask-mongo --url
```

*(On Windows with `--driver=docker`, you can also use `kubectl port-forward -n flask-mongo svc/flask-service 5000:5000` and access `http://localhost:5000` directly.)*

Use the URL printed by Minikube. In a second CMD window, test the root endpoint (replace `<URL>` with the printed URL):

```cmd
curl <URL>/
```

Insert a document:

```cmd
curl -X POST <URL>/data -H "Content-Type: application/json" -d "{\"sampleKey\":\"sampleValue\"}"
```

Retrieve documents:

```cmd
curl <URL>/data
```

Check app/database connectivity:

```cmd
curl <URL>/health
```

Expected response from `/health` when MongoDB is reachable:

```json
{"database":"connected","status":"ok"}
```

## 9. DNS resolution inside Kubernetes

Kubernetes runs a cluster DNS service, normally CoreDNS. Each Service receives a stable DNS name. Pods use the cluster DNS configuration to resolve service names to the Service's virtual IP address.

The Flask pod connects using:

`mongodb:27017`

Because Flask and MongoDB are in the same namespace, the short service name `mongodb` resolves to the MongoDB ClusterIP Service. The fully qualified name is:

`mongodb.flask-mongo.svc.cluster.local`

The `mongodb` Service selects pods labelled `app: mongodb` and forwards TCP port 27017 to the MongoDB container. The Service is `ClusterIP`, so it is reachable from inside the cluster and is not directly exposed externally. The username, password and URI are injected into Flask from a Kubernetes Secret.

## 10. Resource requests and limits

Both workloads use the assignment's sample values:

| Resource | Request | Limit |
|---|---:|---:|
| CPU | 200m (0.2 core) | 500m (0.5 core) |
| Memory | 250Mi | 500Mi |

A **request** is the amount Kubernetes uses when scheduling a pod; it helps ensure the node has enough allocatable resources. A **limit** is the maximum resource usage enforced for the container. CPU usage above the limit is throttled. A container that exceeds its memory limit may be terminated with an OOMKilled status. Requests and limits improve scheduling, fairness and cluster stability.

## 11. Test autoscaling

HPA requires metrics-server and CPU requests on the target containers. Check metrics:

```cmd
kubectl top pods -n flask-mongo
kubectl get hpa -n flask-mongo
```

Generate CPU load from a temporary pod inside the cluster (4 parallel loops to saturate the Gunicorn workers and reliably cross the 70% CPU target):

```cmd
kubectl run load-generator -n flask-mongo --image=busybox:1.36 --restart=Never -- /bin/sh -c "for i in 1 2 3 4; do (while true; do wget -q -O- http://flask-service:5000/ >/dev/null 2>&1; done) & done; wait"
```

In another CMD window, watch HPA and replicas:

```cmd
kubectl get hpa -n flask-mongo --watch
kubectl get pods -n flask-mongo --watch
```

Stop the load generator after observing scaling:

```cmd
kubectl delete pod load-generator -n flask-mongo
```

CPU demand and scale-up timing depend on the machine, Minikube resources and metrics-server sampling interval. HPA may take a short time to react. The HPA will not exceed five replicas and will return toward two after load drops.

## 12. Testing results and issues encountered

All tests below were executed live on **Minikube v1.39.0** (`--driver=docker --memory=2200 --cpus=2`, Kubernetes **v1.37.0**, `containerd://2.3.4`, `MINIKUBE_HOME=E:\minikube`) on Windows 11 (29 Dec 2026).

### Environment & Resource Status

![K8s Resources](screenshots/k8s_resources.png)

- **Node:** `minikube` (`Ready`, `v1.37.0`)
- **PV / PVC:** `mongodb-pv` (`2Gi`, `RWO`, `Retain`, `Bound`) ↔ `mongodb-pvc` (`Bound`)
- **Services:** `flask-service` (`NodePort`, `10.96.8.245:5000`, `nodePort: 30080`), `mongodb` (`ClusterIP`, `10.98.62.1:27017` — internal only)
- **Resource requests / limits (both `flask-app` and `mongodb`):** `requests: {cpu: 200m, memory: 250Mi}`, `limits: {cpu: 500m, memory: 500Mi}`
- **Metrics server:** `1/1 Running` (`metrics-server-768f9f6999-p9tdx`)

### Test Results

| Test | Command / Action | Actual Result | Status |
|---|---|---|---|
| Flask root | `GET /` (via `port-forward` to `svc/flask-service:5000`) | HTTP `200` — `Welcome to the Flask app! The current time is: 2026-12-29T13:45:42.276704+00:00` | Pass |
| Database health | `GET /health` | HTTP `200` — `{"database":"connected","status":"ok"}` | Pass |
| Insert data | `POST /data` with `{"sampleKey":"sampleValue"}` | HTTP `201` — `{"id":"6b33b986e08a2febc96aa3bf","status":"Data inserted"}` | Pass |
| Read data | `GET /data` | HTTP `200` — `[{"sampleKey":"sampleValue"}]` | Pass |

![API Data](screenshots/api_data.png)
![API Health](screenshots/api_health.png)

| DNS resolution | `socket.gethostbyname` inside `flask-app` pod | `mongodb` → `10.98.62.1`, `mongodb.flask-mongo.svc.cluster.local` → `10.98.62.1` | Pass |
| MongoDB auth | Unauthenticated `db.getSiblingDB('flask_db').data.find().toArray()` | Blocked with `Unauthorized` | Pass |
| Replica count | `kubectl get pods -n flask-mongo` | 2/2 `flask-app` pods `1/1 Running`, `mongodb-0` `1/1 Running` | Pass |
| Persistence | Deleted `pod/mongodb-0`, waited for StatefulSet recreation, ran `GET /data` and `GET /health` | HTTP `200` — `[{"sampleKey":"sampleValue"}]` remained intact; `/health` returned `connected` | Pass |
| Autoscaling (HPA) | Deployed `busybox:1.36` load generator with 4 parallel `wget` loops hitting `http://flask-service:5000/` | CPU rose from `5%/70%` → `73%/70%` → `109%/70%` (`219m` avg); HPA scaled `flask-app` from **2 → 4 replicas** (`SuccessfulRescale`) | Pass |

### HPA Scaling Timeline (Actual Observations)

![HPA Scaling](screenshots/hpa_scaling.png)

| Time | Pods | HPA Target (`current/target`) | Replicas |
|---|---:|---|---:|
| Before load | 2 | `cpu: 5%/70%` | 2 |
| 19:17:19 | 2 | `cpu: 73%/70%` | 2 |
| 19:18:20 | 4 | `cpu: 109%/70%` | 2 → scaling |
| 19:18:36 | 4 | `cpu: 109%/70%` | 4 |

Peak resource usage recorded via `kubectl top pods -n flask-mongo`:

![Pod Metrics](screenshots/pod_metrics.png)

- `flask-app-775cb8bb75-ltqxx`: `223m` CPU, `78Mi` memory
- `flask-app-775cb8bb75-tgr6q`: `215m` CPU, `74Mi` memory
- `mongodb-0`: `174m` CPU, `234Mi` memory (well within `500Mi` limit, no OOMKilled)
- `load-generator`: `752m` CPU, `5Mi` memory (deleted after test)

### Issues Encountered & Fixes

1. **MongoDB `readinessProbe` timed out at default `1s`:**
   - **Symptom:** `mongodb-0` stayed `0/1 Running` with `Readiness probe failed: command timed out: "mongosh --quiet --eval db.adminCommand('ping').ok" timed out after 1s`. Because the `mongodb` Service had no Ready endpoints, Flask `/health` returned `503` and both `flask-app` pods stayed `0/1`.
   - **Fix:** Added `timeoutSeconds: 10` to `readinessProbe` in `k8s/mongodb.yaml` (because `mongosh` cold-starts in >1s under the `500m` CPU limit) and deleted the existing `mongodb-0` pod so the StatefulSet recreated it with the updated probe spec. After that, `mongodb-0` became `1/1 Running` in ~15 seconds and both `flask-app` pods immediately passed `/health`.
2. **HPA initially showed `cpu: <unknown>/70%`:**
   - **Cause:** `metrics-server` reported `did not receive metrics for targeted pods (pods might be unready)` while `flask-app` pods were still unready due to Issue #1. Resolved automatically once all pods became `1/1 Running` (dropped to `cpu: 2%/70%`).
3. **Minikube `containerd` runtime & Windows 8 GB RAM constraint:**
   - Used `docker build` + `minikube image load flask-mongodb-app:1.0` for Minikube's `containerd` runtime.
   - Set `MINIKUBE_HOME=E:\minikube` and capped Minikube to `--memory=2200 --cpus=2` (and stopped the Part 1 standalone `mongodb` container) to run smoothly on an 8 GB RAM laptop.
4. **Windows CMD / Docker driver access:**
   - On Windows with `--driver=docker`, `kubectl port-forward -n flask-mongo svc/flask-service 5000:5000` is a convenient non-blocking fallback if `minikube service` URL tunneling is not kept open.

### Persistence test command used

```cmd
kubectl delete pod mongodb-0 -n flask-mongo
kubectl get pods -n flask-mongo --watch
```

After `mongodb-0` was recreated, calling `GET /data` confirmed `[{"sampleKey":"sampleValue"}]` was still present.

## 13. Design choices & alternatives considered

| Area | Choice | Why chosen | Alternative considered & why not chosen |
|---|---|---|---|
| **Flask workload** | `Deployment` (2 replicas) | Stateless app; easy rolling updates, replica management, and HPA support. | `StatefulSet` — unnecessary overhead since Flask stores no local state. |
| **MongoDB workload** | `StatefulSet` (1 replica) | Provides stable pod identity (`mongodb-0`) and predictable persistent storage attachment. | `Deployment` — designed for stateless workloads; risks storage/identity conflicts when scaling or restarting DBs. |
| **MongoDB Service** | `ClusterIP` (internal only) | Security best practice: keeps DB reachable only inside the cluster via CoreDNS (`mongodb:27017`). | `NodePort` / `LoadBalancer` — exposes the database externally, increasing attack surface unnecessarily. |
| **Flask Service** | `NodePort` (`30080`) | Straightforward local access on Minikube without extra controllers. | `LoadBalancer` (needs `minikube tunnel` or cloud LB) / `Ingress` (extra controller overhead for a single service). |
| **Credentials** | Kubernetes `Secret` | Separates DB username, password, and URI from source code and injects them at runtime (in production, add encryption at rest / External Secrets since base64 is not encryption). | Hardcoding in `app.py` or `ConfigMap` — leaks credentials into Git/plain config. |
| **Persistent storage** | `PV` + `PVC` (`hostPath`, `Retain`) | Keeps `/data/db` outside the container layer so data survives pod restarts/deletions on single-node Minikube. | `emptyDir` (loses data on pod deletion) / Cloud CSI StorageClass (requires cloud provider, not needed for local Minikube). |
| **Autoscaling** | `HPA` (`autoscaling/v2`, CPU 70%, 2–5) | Meets assignment requirement and scales automatically under load with `metrics-server`. | Manual `kubectl scale` (no automatic reaction to traffic spikes) / `VPA` (restarts pods for resizing instead of horizontal load sharing). |
| **WSGI server** | `Gunicorn` (2 workers, 4 threads) | Production-ready WSGI server supporting concurrent requests. | Flask built-in dev server — single-threaded/unsuitable for multi-replica container workloads. |
| **Local cluster** | `Minikube` (Docker driver) | Matches assignment recommendation, supports `metrics-server` addon out of the box, and keeps state under `MINIKUBE_HOME`. | Cloud EKS/GKE (paid cost and setup overhead for a local intern task). |

## 14. Troubleshooting

- **ImagePullBackOff:** Confirm the image was loaded into Minikube (`minikube image load flask-mongodb-app:1.0` for `containerd` or built in Minikube's Docker daemon) and matches `k8s/flask.yaml`.
- **PVC Pending:** Confirm the PV and PVC both use `storageClassName: manual`, the PV label matches the PVC selector, and the Minikube host directory exists.
- **MongoDB stuck `0/1 Running`:** Check `kubectl describe pod mongodb-0 -n flask-mongo`. Ensure `readinessProbe` has `timeoutSeconds: 10` (default `1s` is too short for `mongosh` cold-start under `500m` CPU limit). If updating the StatefulSet while the old pod is unready, delete `mongodb-0` so it recreates with the new probe spec.
- **Flask returns 503:** Check MongoDB pod/service and the Secret URI. Inspect logs using `kubectl logs deployment/flask-app -n flask-mongo`.
- **HPA shows unknown CPU:** Confirm `metrics-server` is enabled and ready, target pods are `1/1 Running`, and Flask has CPU requests.
- **Port access issue:** Run `minikube service flask-service -n flask-mongo --url`, or use `kubectl port-forward -n flask-mongo svc/flask-service 5000:5000`.

## 15. Cleanup

```cmd
kubectl delete namespace flask-mongo
kubectl delete pv mongodb-pv
```

The PV reclaim policy is `Retain`, so inspect and manually clean up the Minikube node's `/data/mongodb` directory if you no longer need its data.
