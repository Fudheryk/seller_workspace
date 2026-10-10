#!/bin/bash
find /home/frederic/project/projects/seller_workspace/runtime/logs -type f -name "activity_*.txt" -mtime +15 -exec rm -f {} \;
find /home/frederic/project/projects/seller_workspace/runtime/logs/ -type f -name "*.log" ! -name "refresh_token.log" -mtime +7 -delete
rm -rf /home/frederic/logs/
