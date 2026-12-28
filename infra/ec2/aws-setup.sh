#!/usr/bin/env bash
# One-time setup by an AWS admin, for example in CloudShell: lets only the main
# branch workflow of this repository run commands on the one instance.
# Usage: aws-setup.sh <instance id>
set -euo pipefail
instance=$1
region=ap-northeast-2
account=$(aws sts get-caller-identity --query Account --output text)
provider=arn:aws:iam::$account:oidc-provider/token.actions.githubusercontent.com

aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$provider" >/dev/null 2>&1 ||
  aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com --client-id-list sts.amazonaws.com >/dev/null

# This repository uses GitHub's immutable subject format (names with numeric IDs).
aws iam create-role --role-name grigo-github-deploy --query Role.Arn --output text --assume-role-policy-document '{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {"Federated": "'"$provider"'"},
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {"StringEquals": {
      "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
      "token.actions.githubusercontent.com:sub": "repo:Team-GRiGO@373029988/GRiGO@1509701826:ref:refs/heads/main"
    }}
  }]
}'
aws iam put-role-policy --role-name grigo-github-deploy --policy-name deploy --policy-document '{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": "ssm:SendCommand", "Resource": [
      "arn:aws:ec2:'"$region:$account"':instance/'"$instance"'",
      "arn:aws:ssm:'"$region"'::document/AWS-RunShellScript"
    ]},
    {"Effect": "Allow", "Action": "ssm:GetCommandInvocation", "Resource": "*"}
  ]
}'
echo "Save the role ARN above as the secret AWS_DEPLOY_ROLE_ARN and $instance as EC2_INSTANCE_ID."
