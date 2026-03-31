import QtQuick
import QtQuick3D
import QtQuick3D.Particles3D

Item {
    id: orbRoot
    anchors.fill: parent

    // Compatibility properties required by main.qml
    property bool listening: false
    property bool coreVisible: true
    property real coreOpacity: 1.0
    property bool isSpeaking: false

    View3D {
        anchors.fill: parent
        z: -1

        environment: SceneEnvironment {
            backgroundMode: SceneEnvironment.Transparent
            antialiasingMode: SceneEnvironment.SSAA
            antialiasingQuality: SceneEnvironment.VeryHigh
        }

        camera: PerspectiveCamera {
            position: Qt.vector3d(0, 0, 9)
            fieldOfView: 75
        }

        DirectionalLight {
            brightness: 25
            eulerRotation.x: -40
            eulerRotation.y: 65
        }

        // === DRAMATIC CYAN PLASMA CORE (matches your reference images) ===
        Model {
            id: coreSphere
            source: "#Sphere"
            scale: Qt.vector3d(36, 36, 36)
            visible: orbRoot.coreVisible

            materials: PrincipledMaterial {
                baseColor: "#00ddff"
                emissiveFactor: Qt.vector3d(32, 35, 42)  // intense plasma glow
                roughness: 0.05
                metalness: 0.9
                opacity: orbRoot.coreOpacity
            }

            // Breathing pulse
            SequentialAnimation on scale {
                loops: Animation.Infinite
                NumberAnimation { to: Qt.vector3d(42, 42, 42); duration: 850; easing.type: Easing.InOutSine }
                NumberAnimation { to: Qt.vector3d(32, 32, 32); duration: 850; easing.type: Easing.InOutSine }
            }

            // Slow rotation
            SequentialAnimation on eulerRotation {
                loops: Animation.Infinite
                NumberAnimation { property: "y"; to: 360; duration: 14000 }
            }
        }

        // === OUTER ENERGY HALO ===
        Model {
            source: "#Sphere"
            scale: Qt.vector3d(44, 44, 44)
            opacity: 0.6

            materials: PrincipledMaterial {
                baseColor: "#77aaff"
                emissiveFactor: Qt.vector3d(20, 24, 32)
                roughness: 0.8
                metalness: 0.2
            }
        }

        // === FLOWING ENERGY TENDRILS (starry plasma like your pictures) ===
        ParticleSystem3D {
            ParticleEmitter3D {
                emitRate: 1800
                lifeSpan: 18000
                velocity: Vector3dDirection3D { direction: Qt.vector3d(0, 0, -15) }
                particleScale: 1.8
                particleScaleVariation: 1.2
            }
            ModelParticle3D {
                model: "#Sphere"
                scale: 0.6
                color: "#aaffff"
                colorVariation: 0.6
                fadeInDuration: 800
                fadeOutDuration: 1200
            }
        }

        // === INTENSE GLOW (Bloom + ColorGrading) ===
        Bloom {
            threshold: 0.15
            blur: 4.0
            intensity: 7.5
        }

        ColorGrading {
            tint: Qt.vector3d(0.1, 0.4, 0.8)
            saturation: 2.3
            contrast: 1.6
        }

        // Speak pulse (brighter when talking)
        SequentialAnimation {
            id: speakPulse
            running: orbRoot.isSpeaking
            loops: Animation.Infinite
            NumberAnimation { target: coreSphere; property: "scale"; to: Qt.vector3d(48, 48, 48); duration: 300 }
            NumberAnimation { target: coreSphere; property: "scale"; to: Qt.vector3d(36, 36, 36); duration: 300 }
        }
    }
}
