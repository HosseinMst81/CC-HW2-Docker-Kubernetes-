# EX2 practical deployment and experiment guide

Run the commands from the repository root in Kali Linux. Keep each server in
its own terminal for the VM stage. The load-test settings used for comparisons
are 64 concurrent workers and 60 seconds. A 35-second client timeout is used
with the 30-second Server 1 upstream timeout so the client can record the
server's final response instead of timing out first.

## 1. Direct execution in Kali Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
mkdir -p logs/vm-baseline-rerun
```

Terminal 1 — Server 2:

```bash
python server2.py --host 0.0.0.0 --port 8001 \
  --service-name backend-v1 --workers 1 --max-inflight 4 --delay-ms 250
```

Terminal 2 — Server 1:

```bash
python server1.py --host 0.0.0.0 --port 8000 \
  --service-name gateway-v1 --server2-url http://localhost:8001 \
  --workers 1 --max-inflight 64 --upstream-timeout 30
```

Terminal 3 — Client:

```bash
python client.py --url http://localhost:8000/data \
  --concurrency 64 --duration-seconds 60 --timeout-seconds 35 \
  --log-dir ./logs/vm-baseline-rerun
```

The upstream timeout adjustment addresses the 502 responses in the first
recorded run. That run completed 872 requests: 808 succeeded and 64 returned
502; its all-attempt mean was 4575.201 ms. Keep that original result and use
the rerun as a separate measurement.

## 2. Both servers in one Docker container

```bash
docker build -f Dockerfile.single -t cloud-ex2-single:local .
docker run -d --name cloud-ex2-single \
  -p 8000:8000 -p 8001:8001 cloud-ex2-single:local
docker ps
curl http://localhost:8000/health
curl http://localhost:8000/data
```

Run the same Client command, changing the output directory:

```bash
python client.py --url http://localhost:8000/data \
  --concurrency 64 --duration-seconds 60 --timeout-seconds 35 \
  --log-dir ./logs/docker-single
```

Capture a screenshot of `docker ps` and the successful `/data` response. Then:

```bash
docker logs cloud-ex2-single
docker stop cloud-ex2-single
docker rm cloud-ex2-single
```

`run-both.sh` starts Server 2 and Server 1 as separate processes. Tini forwards
container signals and the script stops the sibling process if either service
exits. Alpine is the base image; Python and the project dependencies are
installed inside a virtual environment.

## 3. Separate services with Docker Compose

```bash
docker compose up -d --build
docker compose ps
docker compose logs --tail 60
curl http://localhost:8000/health
curl http://localhost:8000/data
```

Both services use the shared `Dockerfile.services` image. Compose sets each
service's `*_WORKERS` environment variable to 5. Server 1 reaches Server 2 by
the Compose DNS name `server2`, not `localhost`.

```bash
python client.py --url http://localhost:8000/data \
  --concurrency 64 --duration-seconds 60 --timeout-seconds 35 \
  --log-dir ./logs/docker-compose
docker compose down
```

Capture `docker compose ps` showing both services healthy and the successful
`/data` response.

## 4. Kubernetes with Minikube

Start Minikube and make the application image available inside its node:

```bash
minikube start --driver=docker --cpus=4 --memory=4096
docker build -f Dockerfile.services -t cloud-ex2-services:local .
minikube image load cloud-ex2-services:local
kubectl apply -f k8s/server2.yaml
kubectl apply -f k8s/server1.yaml
kubectl rollout status deployment/server2
kubectl rollout status deployment/server1
kubectl get pods -o wide
kubectl get services
```

Both Deployments start with one Replica and one Uvicorn Worker. Server 1 calls
the `server2` ClusterIP Service. Server 1 is exposed through a NodePort Service
on port 30080.

In a separate terminal, obtain and keep the Minikube Service URL available:

```bash
minikube service server1 --url
```

Use the URL printed by that command in the Client test (append `/data`):

```bash
python client.py --url http://MINIKUBE-SERVICE-URL/data \
  --concurrency 64 --duration-seconds 60 --timeout-seconds 35 \
  --log-dir ./logs/kubernetes-one-replica
```

Replace the example URL with the exact URL printed by Minikube. Do not send
the test directly to a Pod or use `kubectl port-forward pod/...`.

Scale both Deployments to three Replicas and wait for readiness:

```bash
kubectl scale deployment/server1 --replicas=3
kubectl scale deployment/server2 --replicas=3
kubectl rollout status deployment/server1
kubectl rollout status deployment/server2
kubectl get pods -o wide
kubectl get endpointslices -l kubernetes.io/service-name=server1
kubectl get endpointslices -l kubernetes.io/service-name=server2
```

Repeat the Client test with the same URL and settings:

```bash
python client.py --url http://MINIKUBE-SERVICE-URL/data \
  --concurrency 64 --duration-seconds 60 --timeout-seconds 35 \
  --log-dir ./logs/kubernetes-three-replicas
```

Use the `server1_instance` and `server2_instance` columns in each CSV to check
which Pods handled requests. Capture screenshots of the Pods, Services,
EndpointSlices, and Client summaries in both replica configurations.

## Submission evidence

Keep every CSV and Summary file under `logs/`. The report must use the
`Mean response time, all attempts` value from each Summary, include successful
and failed request counts, and compare only runs with the same Client load.
Record the actual URL and any changed Client settings for the Kubernetes runs.

