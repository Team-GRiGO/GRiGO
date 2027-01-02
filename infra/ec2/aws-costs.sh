#!/usr/bin/env bash
# One-time setup by an AWS admin, for example in CloudShell: lets the instance's
# existing role read costs from Cost Explorer. This is not limited to one
# project: the server can read the cost of the whole account.
# Usage: aws-costs.sh <instance id>
set -euo pipefail
instance=$1
profile=$(aws ec2 describe-instances --region ap-northeast-2 --instance-ids "$instance" \
  --query 'Reservations[0].Instances[0].IamInstanceProfile.Arn' --output text)
if [ "$profile" = None ]; then echo "The instance has no role"; exit 1; fi
role=$(aws iam get-instance-profile --instance-profile-name "${profile##*/}" \
  --query 'InstanceProfile.Roles[0].RoleName' --output text)
aws iam put-role-policy --role-name "$role" --policy-name read-costs --policy-document '{
  "Version": "2012-10-17",
  "Statement": [{"Effect": "Allow", "Action": "ce:GetCostAndUsage", "Resource": "*"}]
}'
echo "$role can now read AWS costs."
