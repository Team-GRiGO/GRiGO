#!/usr/bin/env bash
# One-time setup by an AWS admin, for example in CloudShell: lets the instance's
# existing role store and read the landing view and API request counts. Nothing else.
# CloudWatch cannot limit reading to one namespace, so the role can read every metric.
# Usage: aws-traffic.sh <instance id>
# Undo: aws iam delete-role-policy --role-name <role> --policy-name traffic-metrics
set -euo pipefail
instance=$1
profile=$(aws ec2 describe-instances --region ap-northeast-2 --instance-ids "$instance" \
  --query 'Reservations[0].Instances[0].IamInstanceProfile.Arn' --output text)
if [ "$profile" = None ]; then echo "The instance has no role"; exit 1; fi
role=$(aws iam get-instance-profile --instance-profile-name "${profile##*/}" \
  --query 'InstanceProfile.Roles[0].RoleName' --output text)
aws iam put-role-policy --role-name "$role" --policy-name traffic-metrics --policy-document '{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": "cloudwatch:PutMetricData", "Resource": "*",
     "Condition": {"StringEquals": {"cloudwatch:namespace": "GRiGO/Traffic"}}},
    {"Effect": "Allow", "Action": "cloudwatch:GetMetricData", "Resource": "*"}
  ]
}'
echo "$role can now store and read the traffic counts."
