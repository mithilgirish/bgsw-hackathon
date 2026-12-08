#!/bin/bash
set -euo pipefail

case "$1" in
    init)
        chown hadoop /init/name /init/blocks /init/logs1 /init/logs2
        chmod 0755 /init/name /init/blocks /init/logs1 /init/logs2
        ;;
    namenode)
        if [[ ! -f /data/name/current/VERSION ]]; then
            hdfs namenode -format -nonInteractive
        fi
        exec hdfs namenode
        ;;
    datanode) exec hdfs datanode ;;
    resourcemanager)
        if [[ "${HADOOP_FAULT_DEMO:-false}" == true ]]; then
            # Keep the regular configuration and its read-only mounts intact.
            demo_conf="$(mktemp -d)"
            cp -R "$HADOOP_CONF_DIR/." "$demo_conf/"
            chmod u+w "$demo_conf/yarn-site.xml"
            sed -i '/<name>yarn.nm.liveness-monitor.expiry-interval-ms<\/name>/{n;s/60000/180000/;}' \
                "$demo_conf/yarn-site.xml"
            exec yarn --config "$demo_conf" resourcemanager
        fi
        exec yarn resourcemanager
        ;;
    nodemanager) exec yarn nodemanager ;;
    sleepjob)
        jar="$HADOOP_HOME/share/hadoop/mapreduce/hadoop-mapreduce-client-jobclient-3.4.2-tests.jar"
        if [[ ! -r "$jar" ]]; then
            echo "No readable Hadoop 3.4.2 jobclient tests JAR at $jar" >&2
            exit 1
        fi
        exec hadoop jar "$jar" sleep \
            -Dyarn.app.mapreduce.am.env="HADOOP_MAPRED_HOME=$HADOOP_HOME" \
            -Dmapreduce.map.env="HADOOP_MAPRED_HOME=$HADOOP_HOME" \
            -m 1 -r 0 -mt 210000
        ;;
    *) exit 2 ;;
esac
