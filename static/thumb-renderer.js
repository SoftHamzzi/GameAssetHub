import {three, readModel} from './model-assets.js';
import {release} from './viewer.js';

export async function createThumbRenderer(fileURL) {
  const T = await three();
  const renderer = new T.WebGLRenderer({alpha: false, antialias: true});
  const canvas = renderer.domElement;
  renderer.setSize(224, 224, false);
  const scene = new T.Scene(), camera = new T.PerspectiveCamera(34, 1, .01, 20);
  scene.background = new T.Color(0x161720);
  const main = new T.DirectionalLight(0xffefd9, 2.2), rim = new T.DirectionalLight(0xb8ccff, 1);
  main.position.set(4, 5, 3); rim.position.set(-3, 2, -4);
  scene.add(main, rim, new T.HemisphereLight(0xe4edff, 0x69627a, 1.6));
  const rig = new T.Group(), box = new T.Box3(), sphere = new T.Sphere();
  scene.add(rig);
  return {
    async render(file, asset, signal) {
      const {object, root} = await readModel(T, fileURL, file, asset, signal, () => {});
      try {
        signal.throwIfAborted();
        // Read unscaled bounds before attaching to the reused scene.
        box.setFromObject(root);
        if (box.isEmpty()) return null;
        box.getBoundingSphere(sphere);
        if (!Number.isFinite(sphere.radius)) return null;
        const factor = 1 / Math.max(sphere.radius, 1e-8);
        rig.add(object);
        rig.scale.setScalar(factor); rig.position.copy(sphere.center).multiplyScalar(-factor);
        camera.position.set(1, .65, 1).normalize().multiplyScalar(3.9);
        camera.lookAt(0, 0, 0);
        renderer.render(scene, camera);
        return await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
      } finally {
        rig.remove(object);
        release(object); renderer.renderLists.dispose();
      }
    },
    dispose() { renderer.dispose(); renderer.forceContextLoss(); },
  };
}
