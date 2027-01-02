#!/usr/bin/env bash
# One-time setup by an AWS admin, for example in CloudShell: makes the operator audit log
# and lets the instance's existing role write to it and reset the operator's authenticator.
# The role cannot read, change or delete the log, whatever its other policies allow.
# Usage: aws-operator-audit.sh <instance id> <operator user pool id>
set -euo pipefail
instance=$1
pool=$2
region=ap-northeast-2
group=/grigo/operator-audit
account=$(aws sts get-caller-identity --query Account --output text)
profile=$(aws ec2 describe-instances --region "$region" --instance-ids "$instance" \
  --query 'Reservations[0].Instances[0].IamInstanceProfile.Arn' --output text)
if [ "$profile" = None ]; then echo "The instance has no role"; exit 1; fi
role=$(aws iam get-instance-profile --instance-profile-name "${profile##*/}" \
  --query 'InstanceProfile.Roles[0].RoleName' --output text)
pool_arn=$(aws cognito-idp describe-user-pool --region "$region" --user-pool-id "$pool" \
  --query UserPool.Arn --output text)
found=$(aws logs describe-log-groups --region "$region" --log-group-name-prefix "$group" \
  --query "logGroups[?logGroupName=='$group'].logGroupName" --output text)
if [ -z "$found" ]; then aws logs create-log-group --region "$region" --log-group-name "$group"; fi
aws logs put-retention-policy --region "$region" --log-group-name "$group" --retention-in-days 90
log_arn=arn:aws:logs:$region:$account:log-group:$group
aws iam put-role-policy --role-name "$role" --policy-name operator-audit --policy-document '{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": "'"$log_arn"':*"},
    {"Effect": "Deny", "NotAction": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": [
      "'"$log_arn"'", "'"$log_arn"':*"]},
    {"Effect": "Allow", "Action": [
      "cognito-idp:AdminGetUser", "cognito-idp:AdminDeleteSoftwareToken", "cognito-idp:AdminUserGlobalSignOut"
    ], "Resource": "'"$pool_arn"'"}
  ]
}'
echo "$role can now write to $group and reset the operator's authenticator."
