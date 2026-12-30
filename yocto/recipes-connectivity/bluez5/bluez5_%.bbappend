FILESEXTRAPATHS:prepend := "${THISDIR}/files:"
SRC_URI += "file://main.conf file://input.conf file://immersive-bluetooth.conf"

do_install:append() {
    install -d ${D}${sysconfdir}/bluetooth ${D}${sysconfdir}/modprobe.d ${D}${sysconfdir}/modules-load.d
    install -m 0644 ${WORKDIR}/main.conf ${WORKDIR}/input.conf ${D}${sysconfdir}/bluetooth/
    install -m 0644 ${WORKDIR}/immersive-bluetooth.conf ${D}${sysconfdir}/modprobe.d/
    echo uhid > ${D}${sysconfdir}/modules-load.d/immersive-bluetooth.conf
}

FILES:${PN} += "${sysconfdir}/modprobe.d ${sysconfdir}/modules-load.d"
