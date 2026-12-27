# AWS Task Board: production-style practice project

Build and operate a small task-tracking application while practicing the AWS services commonly found in production environments. The API is a Python/Flask container, its task records live in DynamoDB, and a static HTML/JavaScript UI is served through CloudFront.

> **Practice account only:** this stack creates billable services, including an EKS control plane, EC2 workers, a NAT Gateway, load balancers, CloudFront, WAF, GuardDuty, CloudTrail, EFS, and a KMS key. Set an AWS budget alert first, use a disposable account, and follow the teardown section as soon as you finish. Costs vary by region and usage; EKS, NAT Gateway, WAF, CloudTrail, and EFS can incur charges even when idle.

## 1. Architecture and request flow

```text
Browser
  | HTTPS
  v
Route 53 (optional custom hostname) --> CloudFront + CloudFront-scope WAF
                                          | /       private S3 UI bucket (OAC)
                                          | /api/*  ALB origin (HTTP practice origin)
                                          v
                                    Regional WAF --> ALB (AWS Load Balancer Controller)
                                                       |
                                                       v
                                         EKS pods in private subnets
                                         | IRSA             | stdout
                                         v                  v
                                      DynamoDB          CloudWatch*

EKS managed node group -> EC2 instances in a managed Auto Scaling Group
                         <- Cluster Autoscaler responds to pod demand
EBS CSI -> encrypted gp3 EBS volumes (single-node attachment)
EFS CSI -> encrypted shared EFS filesystem (ReadWriteMany)

EventBridge schedule -> Lambda -> DynamoDB count + Secrets Manager HMAC key
CodePipeline (S3 source ZIP) -> CodeBuild/tests/Docker build -> ECR
CloudTrail -> private S3 audit bucket; optional GuardDuty analyzes account activity
SSM Parameter Store -> non-secret application configuration
KMS -> encryption for DynamoDB, ECR, EFS, Secrets Manager, and pipeline artifacts
```

`*` EKS control-plane, Lambda, CodeBuild, WAF, and CloudTrail activity has AWS-native logging/metrics. The API writes structured errors and request logs to container stdout; view those with `kubectl logs`.

The CloudFront API origin is optional during the initial Terraform apply: the ALB hostname does not exist until the Kubernetes Ingress creates it. The guide applies Terraform once to create the platform, installs the ALB controller and app, then applies Terraform again with the ALB hostname to enable the HTTPS CloudFront `/api/*` route. CloudFront talks HTTP to the ALB in this practice setup; for a real production system, configure TLS from CloudFront to an HTTPS ALB origin.

## 2. AWS service map

| Service | How this project uses it |
| --- | --- |
| EC2 / Auto Scaling Groups | EKS managed worker nodes are EC2 instances in an EKS-managed ASG. Cluster Autoscaler changes the ASG desired capacity between 1 and 4 nodes. |
| EKS | Runs the API Deployment, Service, Ingress, and HPA across private subnets. |
| Lambda | Scheduled daily task-count report, with an HMAC signature. |
| VPC | Two public and two private subnets over two Availability Zones; workers are private. One NAT Gateway is used to limit practice cost. |
| ELB | AWS Load Balancer Controller creates an internet-facing ALB for the Ingress. An optional manifest creates an NLB for comparison. |
| Route 53 | Optional DNS validation and alias record for a hostname in a hosted zone you already own. |
| CloudFront | HTTPS UI delivery and optional `/api/*` proxy; S3 is private behind Origin Access Control (OAC). |
| S3 | Private UI, CodePipeline source/artifacts, and CloudTrail audit-log buckets. |
| EBS / EFS | EBS CSI-backed encrypted `gp3` PVC and EFS CSI-backed shared `ReadWriteMany` PVC are included as storage exercises. |
| IAM | Separate least-purpose roles for EKS, nodes, API/DynamoDB (IRSA), controllers, Lambda, CodeBuild, and CodePipeline. |
| Secrets Manager / SSM | Lambda creates and uses a signing key in Secrets Manager; the table name is stored in Parameter Store. |
| KMS | Customer-managed key for DynamoDB, ECR, EFS, Secrets Manager, and CodePipeline artifacts. |
| WAF / GuardDuty | Managed common-rule and rate-limit ACLs for CloudFront and ALB; GuardDuty detector is optional and disabled by default because account/region subscription and billing eligibility vary. |
| CloudWatch / CloudTrail | EKS control-plane, Lambda and CodeBuild logs; WAF metrics; account audit events delivered to S3. |
| ECR | Private container repository with scan-on-push. |
| CodePipeline / CodeBuild | Upload a source ZIP to S3 to run tests and build/push a tagged image to ECR. EKS rollout remains a deliberate manual approval step. |

## 3. Prerequisites: Ubuntu on AWS

Use an **Ubuntu 24.04 LTS EC2 instance as the administration host** (or an Ubuntu machine with network access to AWS). The application itself runs in EKS; this Ubuntu host is where you run Terraform, AWS CLI, Docker, `kubectl`, and Helm. Do not deploy the API directly onto the admin host.

Create or select a small Ubuntu EC2 instance in the AWS console, restrict inbound SSH to your own IP address, and attach an instance profile for your dedicated practice operator role. Terraform needs permission to create the stack resources and IAM roles listed in `infra/terraform`; use a disposable account and a narrowly scoped role where practical. The EKS API is restricted to the host's public IPv4 address. Do not use root credentials, store long-lived access keys on the instance, or commit credentials/state files.

Connect to the Ubuntu instance using SSH, then install the required tools:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg git unzip zip python3 python3-venv python3-pip

# AWS CLI v2 (x86_64 and Graviton/arm64)
case "$(uname -m)" in
  x86_64) AWS_CLI_ARCH=x86_64 ;;
  aarch64|arm64) AWS_CLI_ARCH=aarch64 ;;
  *) echo "Unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac
curl -fsS "https://awscli.amazonaws.com/awscli-exe-linux-${AWS_CLI_ARCH}.zip" -o /tmp/awscliv2.zip
unzip -q /tmp/awscliv2.zip -d /tmp
sudo /tmp/aws/install
rm -rf /tmp/aws /tmp/awscliv2.zip

# Terraform from HashiCorp's signed Ubuntu package repository
curl -fsSL https://apt.releases.hashicorp.com/gpg |
  sudo gpg --dearmor --yes -o /usr/share/keyrings/hashicorp-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(. /etc/os-release && echo "$VERSION_CODENAME") main" |
  sudo tee /etc/apt/sources.list.d/hashicorp.list >/dev/null
sudo chmod 0644 /usr/share/keyrings/hashicorp-archive-keyring.gpg

# Docker Engine and Compose plugin
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg |
  sudo gpg --dearmor --yes -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" |
  sudo tee /etc/apt/sources.list.d/docker.list >/dev/null

sudo apt-get update
sudo apt-get install -y terraform docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
```

Install `kubectl` and Helm:

```bash
case "$(dpkg --print-architecture)" in
  amd64) KUBECTL_ARCH=amd64 ;;
  arm64) KUBECTL_ARCH=arm64 ;;
  *) echo "Unsupported architecture: $(dpkg --print-architecture)" >&2; exit 1 ;;
esac
KUBECTL_VERSION="$(curl -fsSL https://dl.k8s.io/release/stable.txt)"
curl -fsSLO "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${KUBECTL_ARCH}/kubectl"
curl -fsSLO "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${KUBECTL_ARCH}/kubectl.sha256"
echo "$(cat kubectl.sha256)  kubectl" | sha256sum --check
sudo install -o root -g root -m 0755 kubectl /usr/local/bin/kubectl
rm -f kubectl kubectl.sha256

curl -fsSL https://baltocdn.com/helm/signing.asc |
  gpg --dearmor --yes | sudo tee /usr/share/keyrings/helm.gpg >/dev/null
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/helm.gpg] https://baltocdn.com/helm/stable/debian/ all main" |
  sudo tee /etc/apt/sources.list.d/helm-stable-debian.list >/dev/null
sudo apt-get update
sudo apt-get install -y helm
```

Get the project onto the Ubuntu host using **one** of these methods.

Clone a public GitHub repository once from the EC2 terminal:

```bash
cd ~
git clone https://github.com/sarveshwankhade35/AWS_Devops_Production_Level_Project.git
cd ~/AWS_Devops_Production_Level_Project
```

Do not run `git init`, add `origin`, or create a branch after `git clone`; clone already sets these up. If the directory already exists, do not delete it to clone again. Check it first:

```bash
cd ~/AWS_Devops_Production_Level_Project
git status --short --branch
```

Use `git pull --ff-only` only after the updated project files have been committed and pushed to that remote. A fresh clone will not include unpushed changes.

Alternatively, copy the folder from your computer using SCP/SFTP. Run this from a terminal on your computer (not from the EC2 shell), changing the key path and EC2 DNS name:

```bash
scp -i /path/to/your-ubuntu-key.pem -r \
  ./AWS_Devops_Production_Level_Project \
  ubuntu@YOUR_EC2_PUBLIC_DNS:~/
```

Log out of SSH and reconnect so the Docker group membership takes effect (or run `newgrp docker` to open a shell with the new group). Docker group membership grants root-equivalent access to the host. In the new SSH session:

```bash
cd ~/AWS_Devops_Production_Level_Project
aws --version
terraform version
docker version
docker compose version
kubectl version --client
helm version
python3 --version
aws sts get-caller-identity
```

If `aws sts get-caller-identity` reports `Unable to locate credentials`, attach an EC2 instance profile to this instance with the permissions needed to manage this practice stack, then retry. Do not paste access keys into the terminal or use `aws configure` with long-lived IAM user keys. If you are using Ubuntu outside EC2, use `aws configure sso` with IAM Identity Center. Check that the selected region supports EKS 1.35 and that the account has sufficient EKS/VPC/EC2 quotas. The Ubuntu EC2 admin host itself is billable; stop or terminate it when you no longer need it.

## 4. Run locally first

From the project root on Ubuntu, the local stack uses Docker Compose and DynamoDB Local; it does not create AWS resources.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r app/requirements.txt pytest
python -m pytest app/tests -q
docker compose up --build
```

In a second SSH session (or a second terminal):

```bash
curl --fail http://localhost:8080/healthz
curl --fail --request POST http://localhost:8080/api/tasks \
  --header 'Content-Type: application/json' \
  --data '{"title":"Practice DynamoDB"}'
curl --fail http://localhost:8080/api/tasks
```

Open an SSH tunnel if you want to view the local API from your own computer:

```bash
ssh -L 8080:localhost:8080 ubuntu@YOUR_EC2_PUBLIC_DNS
```

Then visit `http://localhost:8080/api/tasks` on your computer to inspect the local JSON API. The static UI is served separately in AWS in the deployment steps below. Stop the local containers with `Ctrl+C`, then run:

```bash
docker compose down
```

## 5. Configure and create the AWS foundation

Run all commands from the **project root on Ubuntu**. Restrict the EKS Kubernetes API endpoint to the admin host's current public IPv4 address. If the address changes, update `admin_cidr` and re-apply Terraform.

```bash
export AWS_REGION="us-east-1"
MY_IP="$(curl -fsS https://checkip.amazonaws.com | tr -d '\r\n')"
export ADMIN_CIDR="${MY_IP}/32"

cat > infra/terraform/terraform.tfvars <<EOF
aws_region = "${AWS_REGION}"
admin_cidr = "${ADMIN_CIDR}"
node_desired_size = 2
api_origin_domain = ""
app_domain = ""
route53_zone_id = ""
enable_guardduty = false
EOF
chmod 600 infra/terraform/terraform.tfvars

terraform -chdir=infra/terraform init
terraform -chdir=infra/terraform fmt -check
terraform -chdir=infra/terraform validate
terraform -chdir=infra/terraform plan -out=practice.tfplan
terraform -chdir=infra/terraform apply practice.tfplan
```

Read the plan before applying it. `admin_cidr` must be a single IPv4 CIDR such as `203.0.113.4/32`; do not use `0.0.0.0/0`. Terraform state is local in this exercise and contains infrastructure metadata. Keep it private, back it up securely, and never delete the project directory while resources exist. A real team should use a secured remote state backend with locking and backups. If you delete/re-clone the directory and lose its state, **do not run `terraform apply` or `terraform destroy`** until the original state is restored or the existing AWS resources are safely imported.

GuardDuty is disabled by default. If your account is eligible and GuardDuty has been enabled for this account and region, opt in by setting `enable_guardduty = true` in `terraform.tfvars`, then run `terraform plan` and review it before applying. If AWS returns `SubscriptionRequiredException`, leave it false; the rest of the stack does not depend on GuardDuty.

If you own a domain and already have its **public Route 53 hosted zone**, set `app_domain` to the hostname (for example `tasks.example.com`) and `route53_zone_id` to that zone ID before the first apply. Terraform requests and validates an ACM certificate in `us-east-1`, then creates the Route 53 alias to CloudFront. Otherwise leave both empty and use the CloudFront hostname.

Inspect outputs:

```bash
terraform -chdir=infra/terraform output
export CLUSTER_NAME="$(terraform -chdir=infra/terraform output -raw cluster_name)"
export VPC_ID="$(terraform -chdir=infra/terraform output -raw vpc_id)"
export TABLE_NAME="$(terraform -chdir=infra/terraform output -raw tasks_table_name)"
export ECR_URI="$(terraform -chdir=infra/terraform output -raw ecr_repository_url)"
export AWS_REGION="$(terraform -chdir=infra/terraform output -raw aws_region)"
aws eks update-kubeconfig --region "$AWS_REGION" --name "$CLUSTER_NAME"
kubectl get nodes
```

Terraform creates two private worker subnets and one NAT Gateway shared by them. This saves on hourly NAT charges, but is **not** AZ-resilient. A production design normally uses a NAT Gateway per AZ, private service endpoints where appropriate, and a remote Terraform backend.

## 6. Install Kubernetes autoscaling and the ALB controller

Cluster Autoscaler watches pending pods and adjusts the managed node-group ASG; HPA scales the app pods. The Terraform-created IAM roles use EKS OIDC/IRSA rather than static AWS access keys.

```bash
helm repo add metrics-server https://kubernetes-sigs.github.io/metrics-server/
helm repo update
helm upgrade --install metrics-server metrics-server/metrics-server \
  --namespace kube-system --create-namespace

AUTOSCALER_ROLE="$(terraform -chdir=infra/terraform output -raw cluster_autoscaler_role_arn)"
kubectl create serviceaccount cluster-autoscaler -n kube-system \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl annotate serviceaccount cluster-autoscaler -n kube-system \
  "eks.amazonaws.com/role-arn=${AUTOSCALER_ROLE}" --overwrite
helm repo add autoscaler https://kubernetes.github.io/autoscaler
helm repo update
helm upgrade --install cluster-autoscaler autoscaler/cluster-autoscaler \
  --namespace kube-system \
  --set "autoDiscovery.clusterName=${CLUSTER_NAME}" \
  --set "awsRegion=${AWS_REGION}" \
  --set image.tag=v1.35.0 \
  --set rbac.serviceAccount.create=false \
  --set rbac.serviceAccount.name=cluster-autoscaler

LB_ROLE="$(terraform -chdir=infra/terraform output -raw load_balancer_controller_role_arn)"
kubectl create serviceaccount aws-load-balancer-controller -n kube-system \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl annotate serviceaccount aws-load-balancer-controller -n kube-system \
  "eks.amazonaws.com/role-arn=${LB_ROLE}" --overwrite
helm repo add eks https://aws.github.io/eks-charts
helm repo update
helm upgrade --install aws-load-balancer-controller eks/aws-load-balancer-controller \
  --namespace kube-system \
  --set "clusterName=${CLUSTER_NAME}" \
  --set "region=${AWS_REGION}" \
  --set "vpcId=${VPC_ID}" \
  --set serviceAccount.create=false \
  --set serviceAccount.name=aws-load-balancer-controller

kubectl get deployments -n kube-system
```

The controller chart and metrics-server are installed from their upstream Helm repositories. Review and pin chart versions for repeatable production deployments. If you later remove/recreate the cluster, these in-cluster Helm releases and service accounts must be installed again.

## 7. Build and deploy the Task Board API

For the first image, build and push from the Ubuntu host. EKS worker nodes pull from ECR using their node role.

```bash
AWS_ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
ECR_HOST="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
aws ecr get-login-password --region "$AWS_REGION" |
  docker login --username AWS --password-stdin "$ECR_HOST"
docker build -f app/Dockerfile -t "${ECR_URI}:initial" app
docker push "${ECR_URI}:initial"
docker tag "${ECR_URI}:initial" "${ECR_URI}:latest"
docker push "${ECR_URI}:latest"
```

Create rendered manifests without editing the source YAML:

```bash
mkdir -p deploy-generated
APP_ROLE_ARN="$(terraform -chdir=infra/terraform output -raw app_irsa_role_arn)"
REGIONAL_WAF_ARN="$(terraform -chdir=infra/terraform output -raw regional_waf_arn)"
EFS_ID="$(terraform -chdir=infra/terraform output -raw efs_file_system_id)"

sed "s|__APP_ROLE_ARN__|${APP_ROLE_ARN}|g" \
  k8s/service-account.yaml > deploy-generated/service-account.yaml
sed -e "s|__IMAGE_URI__|${ECR_URI}|g" \
    -e "s|__TABLE_NAME__|${TABLE_NAME}|g" \
    -e "s|__AWS_REGION__|${AWS_REGION}|g" \
  k8s/deployment.yaml > deploy-generated/deployment.yaml
sed "s|__REGIONAL_WAF_ARN__|${REGIONAL_WAF_ARN}|g" \
  k8s/ingress.yaml > deploy-generated/ingress.yaml
sed "s|__EFS_ID__|${EFS_ID}|g" \
  k8s/efs-storage.yaml > deploy-generated/efs-storage.yaml

kubectl apply -f k8s/namespace.yaml
kubectl apply -f deploy-generated/service-account.yaml
kubectl apply -f deploy-generated/deployment.yaml
kubectl apply -f k8s/service.yaml
kubectl apply -f k8s/storageclass-gp3.yaml
kubectl apply -f k8s/hpa.yaml
kubectl apply -f deploy-generated/ingress.yaml
kubectl rollout status deployment/taskboard-api -n taskboard --timeout=10m
kubectl get pods,svc,ingress,hpa -n taskboard
```

The API gets DynamoDB permissions only from its IRSA role. `/healthz` is a liveness check; `/readyz` checks DynamoDB access. The API is intentionally a small **unauthenticated practice app**: do not put real or sensitive data in it or expose it as a production service without adding authentication, authorization, and an HTTPS ALB origin.

Wait for the Ingress to show an ALB hostname:

```bash
kubectl get ingress taskboard -n taskboard --watch
```

Stop watching with `Ctrl+C` after `ADDRESS` is populated. Connect CloudFront to that ALB origin; this reconfigures the existing distribution and can take several minutes:

```bash
ALB_HOST="$(kubectl get ingress taskboard -n taskboard \
  -o jsonpath='{.status.loadBalancer.ingress[0].hostname}')"
sed -i "s|^api_origin_domain = \"\"$|api_origin_domain = \"${ALB_HOST}\"|" \
  infra/terraform/terraform.tfvars
terraform -chdir=infra/terraform apply
export DISTRIBUTION_ID="$(terraform -chdir=infra/terraform output -raw cloudfront_distribution_id)"
aws cloudfront wait distribution-deployed --id "$DISTRIBUTION_ID"
```

With a configured `app_domain`, the UI URL is that hostname; otherwise:

```bash
export UI_URL="https://$(terraform -chdir=infra/terraform output -raw cloudfront_domain)"
# If you configured app_domain, use that hostname instead:
# export UI_URL="https://tasks.example.com"
```

CloudFront serves the UI from S3 and forwards `/api/*` to the ALB. The UI calls the same hostname, so it does not need a separate API URL or browser CORS exception.

## 8. Publish the UI and verify end to end

Wait for the distribution update to finish before testing. Upload the static files and invalidate cached content:

```bash
WEB_BUCKET="$(terraform -chdir=infra/terraform output -raw frontend_bucket)"
aws s3 sync app/static "s3://${WEB_BUCKET}" --delete
aws cloudfront create-invalidation --distribution-id "$DISTRIBUTION_ID" --paths '/*'
```

Open `$UI_URL` in a browser, create a task, and change its status. API checks:

```bash
curl --fail "$UI_URL/api/tasks"
curl --fail --request POST "$UI_URL/api/tasks" \
  --header 'Content-Type: application/json' \
  --data '{"title":"Verify the production-style flow"}'
kubectl logs -n taskboard deployment/taskboard-api --tail=50
aws dynamodb scan --table-name "$TABLE_NAME" --region "$AWS_REGION"
```

If an API call fails, check the pod readiness and ALB target health before changing infrastructure:

```bash
kubectl describe pods -n taskboard
kubectl describe ingress taskboard -n taskboard
kubectl logs -n kube-system deployment/aws-load-balancer-controller --tail=100
```

## 9. Exercise the remaining services

### EBS (gp3) and EFS (shared)

These are deliberately standalone claims so the API does not depend on a volume. EBS is `ReadWriteOnce`; EFS is shared `ReadWriteMany`. EBS provisioning requires a pod consumer because the StorageClass waits for a node placement.

```bash
kubectl apply -f k8s/ebs-claim.yaml
kubectl apply -f deploy-generated/efs-storage.yaml
kubectl apply -f k8s/storage-smoke.yaml
kubectl wait --for=condition=Ready pod/ebs-smoke pod/efs-smoke -n taskboard --timeout=10m
kubectl exec -n taskboard ebs-smoke -- cat /data/mounted.txt
kubectl exec -n taskboard efs-smoke -- cat /shared/mounted.txt
kubectl get pvc -n taskboard
```

To practice an NLB as an alternative to the Ingress ALB (creates a second billable public load balancer):

```bash
kubectl apply -f k8s/nlb-service.yaml
kubectl get service taskboard-api-nlb -n taskboard --watch
```

Stop watching when `EXTERNAL-IP` is populated. Remove the NLB after the experiment:

```bash
kubectl delete -f k8s/nlb-service.yaml
```

### Lambda, EventBridge, and Secrets Manager

The EventBridge rule invokes a Lambda once per day. It counts DynamoDB records and signs the report with a random key stored in Secrets Manager; the key itself is never logged.

```bash
LAMBDA_NAME="$(terraform -chdir=infra/terraform output -raw daily_report_lambda_name)"
mkdir -p deploy-generated
printf '{}' > deploy-generated/lambda-input.json
aws lambda invoke --function-name "$LAMBDA_NAME" --region "$AWS_REGION" \
  --payload fileb://deploy-generated/lambda-input.json \
  deploy-generated/lambda-result.json
cat deploy-generated/lambda-result.json
```

The first successful invocation creates the signing-key value in Secrets Manager. The app's table name is in Parameter Store:

```bash
PARAMETER_NAME="$(terraform -chdir=infra/terraform output -raw tasks_table_parameter)"
aws ssm get-parameter --name "$PARAMETER_NAME" --region "$AWS_REGION"
```

### CodePipeline / CodeBuild / ECR

The pipeline uses an S3 ZIP source (so no GitHub connection or external credential is needed). It runs the tests, builds the container in privileged CodeBuild, and pushes both a unique build-number tag and `latest` to ECR. It intentionally does **not** deploy to EKS automatically.

```bash
SOURCE_BUCKET="$(terraform -chdir=infra/terraform output -raw pipeline_source_bucket)"
zip -r source.zip app -x '*/__pycache__/*' '*.pyc'
aws s3 cp source.zip "s3://${SOURCE_BUCKET}/source.zip" --region "$AWS_REGION"
PIPELINE_NAME="$(terraform -chdir=infra/terraform output -raw pipeline_name)"
aws codepipeline get-pipeline-state --name "$PIPELINE_NAME" --region "$AWS_REGION"
```

Wait until the pipeline's Build stage is `Succeeded`, then roll out the immutable image tag it produced:

```bash
BUILD_ID="$(aws codebuild list-builds-for-project \
  --project-name "$PIPELINE_NAME" --sort-order DESCENDING \
  --query 'ids[0]' --output text --region "$AWS_REGION")"
BUILD_NUMBER="$(aws codebuild batch-get-builds --ids "$BUILD_ID" \
  --query 'builds[0].buildNumber' --output text --region "$AWS_REGION")"
kubectl set image deployment/taskboard-api "api=${ECR_URI}:${BUILD_NUMBER}" -n taskboard
kubectl rollout status deployment/taskboard-api -n taskboard
```

For repeat builds, create a fresh ZIP and upload it to the same `source.zip` key. Inspect CodeBuild logs in CloudWatch if the pipeline fails.

### CloudWatch, CloudTrail, GuardDuty, WAF, and Route 53

- **CloudWatch:** EKS control-plane logs, Lambda and CodeBuild logs, plus WAF metrics are enabled. Inspect them in the AWS console or:

  ```bash
  aws logs tail "/aws/eks/${CLUSTER_NAME}/cluster" --since 1h --region "$AWS_REGION"
  aws logs tail "/aws/lambda/${LAMBDA_NAME}" --since 1h --region "$AWS_REGION"
  ```

- **CloudTrail:** the multi-region management-event trail writes to the private bucket shown by `terraform output cloudtrail_bucket`. Verify `IsLogging` in the CloudTrail console.
- **GuardDuty:** optional and disabled by default. Set `enable_guardduty = true` only when your account is eligible and subscribed in the target region; AWS may return `SubscriptionRequiredException` otherwise.
- **WAF:** the regional ACL protects the ALB and the CloudFront-scope ACL protects CloudFront. Inspect sampled requests and CloudWatch metrics; the rate rule blocks an IP after the configured request threshold.
- **Route 53:** when both `app_domain` and `route53_zone_id` are supplied, Terraform creates DNS validation records and a CloudFront alias record. Leave both blank if you do not own a domain/hosted zone.
- **KMS:** the customer-managed key encrypts the supported resources listed above. Terraform schedules the key for deletion during teardown using the configured seven-day waiting period.

## 10. Scaling experiments

Observe the pod and node counts:

```bash
kubectl get hpa,pods,nodes -n taskboard --watch
```

Generate load from a separate terminal using a tool such as `hey` or `k6`, then observe HPA behavior. If pods remain pending after node capacity is exhausted, inspect the Cluster Autoscaler logs:

```bash
kubectl logs -n kube-system deployment/cluster-autoscaler --tail=100
kubectl describe hpa taskboard-api -n taskboard
```

The app HPA range is 2–6 pods; the node group ASG range is 1–4 `t3.small` instances. The defaults are intentionally small. Scaling and load tests still incur charges.

## 11. Troubleshooting checklist

```bash
aws sts get-caller-identity
kubectl get nodes
kubectl get pods,svc,ingress,hpa -n taskboard
kubectl describe pod -n taskboard
kubectl logs -n taskboard deployment/taskboard-api --tail=100
kubectl logs -n kube-system deployment/aws-load-balancer-controller --tail=100
terraform -chdir=infra/terraform plan
```

- **Docker socket permission denied:** run `sudo usermod -aG docker "$USER"`, then log out and reconnect or run `newgrp docker`. Verify `docker version` shows both Client and Server before using Compose.
- **`helm: command not found`:** complete the Helm installation commands in section 3, then verify with `helm version`.
- **AWS `NoCredentials`:** attach an EC2 instance profile to the admin host and verify with `aws sts get-caller-identity`. Avoid long-lived IAM user keys.
- **GuardDuty `SubscriptionRequiredException`:** keep `enable_guardduty = false` (the default). Do not comment out only the Terraform resource header; the complete block must remain intact.
- **Terraform `Unsupported argument` after editing GuardDuty:** restore the original complete `aws_guardduty_detector` block and set `enable_guardduty = false` instead of deleting only its first line. Run `terraform fmt -check` and `terraform validate` before planning.
- **Terraform state was deleted while re-cloning:** stop before `apply`/`destroy`. Restore the matching state backup or follow a deliberate resource-import/recovery procedure; a new empty state cannot safely manage resources already created in AWS.
- **Local Compose image/init failure:** use the project’s current `docker-compose.yml`, `app/Dockerfile`, and `app/init_dynamodb.py`. The initializer is built from the app image and does not pull a separate AWS CLI image.
- **EKS API timeout:** check your current public IP against `admin_cidr`, your VPN, and the endpoint security-group/network path.
- **Pods cannot pull the image:** verify the image URI/tag and that the node role has ECR read access.
- **`/readyz` fails:** check `TASKS_TABLE`, the API IRSA annotation, OIDC trust subject, and DynamoDB IAM policy.
- **Ingress has no address:** check the ALB controller pod/IRSA role, public-subnet role tags, and the Ingress WAF ARN.
- **CloudFront returns an error for `/api/*`:** ensure Terraform was re-applied with the actual ALB DNS name and the distribution update is deployed.
- **HPA shows unknown metrics:** wait for metrics-server, then inspect its pods/logs and resource requests.
- **PVC pending:** EBS needs a scheduled pod and the CSI driver; EFS needs the EFS CSI add-on, NFS access, and a valid file-system ID.
- **CodeBuild cannot push:** inspect its CloudWatch log stream, ECR repository name, privileged Docker setting, and role permissions.

## 12. Teardown (do this after practice)

Delete Kubernetes-created load balancers and PVCs before deleting the EKS cluster. This prevents orphaned ALBs/NLBs and releases EBS/EFS claims.

```bash
kubectl delete -f k8s/nlb-service.yaml --ignore-not-found=true
kubectl delete -f k8s/storage-smoke.yaml --ignore-not-found=true
kubectl delete namespace taskboard --wait=true
terraform -chdir=infra/terraform destroy
```

Review the destroy plan and confirm only this practice stack is selected. Terraform is configured to empty/delete its practice S3 buckets, delete ECR images, and immediately delete the report secret. The KMS key remains **pending deletion for seven days**; cancel the deletion if you intentionally keep the project. CloudFront, EKS, and load-balancer cleanup can take several minutes. Recheck EC2, NAT Gateways, EKS, ELB, EFS, CloudFront, WAF, and S3 in the console for leftovers. Do not delete shared resources or resources belonging to another project.

## 13. Production-hardening discussion

This is an educational reference, not a production-ready service. Before adapting it, consider private EKS API endpoints, NAT per AZ or VPC endpoints, HTTPS/TLS to the ALB origin, authentication and authorization, restrictive CORS, private/admin-only ingress, secrets CSI integration and rotation, immutable artifact promotion, automated gated deployment/rollback, remote encrypted Terraform state with locking, central log retention/alerts, GuardDuty organization configuration, backup/restore tests, EKS version upgrade policy, and tighter IAM permissions. CloudFront and ALB are both public in this learning design.
