// The live 3D map: one platform for each machine, one shape for each session.
// A hexagon is a session that Reachy started. A sphere is a session that the user started.
import * as THREE from 'three';
import { OrbitControls } from './vendor/OrbitControls.js';

const COLORS = { working: 0x5aa9ff, needs_you: 0xffa94d, idle: 0x3dd6b0, ended: 0x9aa6b5 };
const SPACING = 9;
const HOME = new THREE.Vector3(0, 9, 15);

export function createMap(container, labelLayer, onSelect) {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  } catch (error) {
    container.textContent = 'This browser cannot show the 3D map. Use the session table below.';
    return { update() {}, zoom() {}, fit() {}, dispose() {} };
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  container.appendChild(renderer.domElement);
  renderer.domElement.setAttribute('role', 'img');

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 200);
  camera.position.copy(HOME);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.maxPolarAngle = 1.45;
  controls.minDistance = 5;
  controls.maxDistance = 60;

  scene.add(new THREE.AmbientLight(0xffffff, 0.9));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(6, 12, 8);
  scene.add(sun);
  const grid = new THREE.GridHelper(80, 80, 0x1b222d, 0x1b222d);
  grid.position.y = -0.14;
  scene.add(grid);

  const world = new THREE.Group();
  scene.add(world);
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  let items = []; // { mesh, ring, label, session } and machine labels
  let signature = '';
  let span = SPACING;

  function resize() {
    const width = container.clientWidth || 600;
    const height = container.clientHeight || 420;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
  }
  const observer = new ResizeObserver(resize);
  observer.observe(container);
  resize();

  function clear() {
    world.traverse((node) => {
      if (node.geometry) node.geometry.dispose();
      if (node.material) node.material.dispose();
    });
    world.clear();
    labelLayer.replaceChildren();
    items = [];
  }

  function addLabel(text, className) {
    const label = document.createElement('div');
    label.className = 'map-label ' + (className || '');
    label.textContent = text;
    labelLayer.appendChild(label);
    return label;
  }

  function build(machines, sessions) {
    clear();
    span = Math.max(1, machines.length) * SPACING;
    machines.forEach((machine, index) => {
      const x = (index - (machines.length - 1) / 2) * SPACING;
      const base = new THREE.Mesh(
        new THREE.CylinderGeometry(3.4, 3.4, 0.25, 64),
        new THREE.MeshStandardMaterial({ color: 0x151c26, roughness: 0.9 }),
      );
      base.position.set(x, 0, 0);
      world.add(base);
      const rim = new THREE.Mesh(
        new THREE.TorusGeometry(3.4, 0.03, 8, 96),
        new THREE.MeshBasicMaterial({ color: machine.is_local ? 0x5aa9ff : 0x3a4656 }),
      );
      rim.rotation.x = Math.PI / 2;
      rim.position.set(x, 0.13, 0);
      world.add(rim);
      const anchor = new THREE.Object3D();
      anchor.position.set(x, 0, 3.9);
      world.add(anchor);
      const note = machine.is_local ? ' (this machine)' : machine.relay ? ' (relay on)' : '';
      items.push({ mesh: anchor, label: addLabel(machine.name + note, 'machine') });

      const here = sessions.filter((s) => s.machine === machine.name);
      here.forEach((session, i) => {
        const angle = (i / Math.max(1, here.length)) * Math.PI * 2 + Math.PI / 2;
        const radius = here.length === 1 ? 0 : Math.min(2.3, 1.1 + here.length * 0.22);
        const ended = session.state === 'ended';
        const geometry = session.started_by_reachy
          ? new THREE.CylinderGeometry(0.6, 0.6, 0.55, 6)
          : new THREE.SphereGeometry(0.5, 32, 20);
        const material = new THREE.MeshStandardMaterial({
          color: COLORS[session.state] || COLORS.ended,
          roughness: 0.45,
          wireframe: ended,
        });
        const mesh = new THREE.Mesh(geometry, material);
        mesh.position.set(x + Math.cos(angle) * radius, 0.75, Math.sin(angle) * radius);
        mesh.userData = { sessionId: session.session_id, baseY: 0.75, phase: i * 1.7, state: session.state };
        world.add(mesh);
        let ring = null;
        if (session.state === 'needs_you') {
          ring = new THREE.Mesh(
            new THREE.TorusGeometry(0.95, 0.035, 8, 64),
            new THREE.MeshBasicMaterial({ color: COLORS.needs_you, transparent: true, opacity: 0.8 }),
          );
          ring.rotation.x = Math.PI / 2;
          ring.position.copy(mesh.position);
          world.add(ring);
        }
        items.push({ mesh, ring, label: addLabel(session.project, ''), session: true, offset: 0.75 });
      });
    });
  }

  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();
  let downAt = null;
  renderer.domElement.addEventListener('pointerdown', (event) => { downAt = [event.clientX, event.clientY]; });
  renderer.domElement.addEventListener('pointerup', (event) => {
    if (!downAt || Math.hypot(event.clientX - downAt[0], event.clientY - downAt[1]) > 5) return;
    const box = renderer.domElement.getBoundingClientRect();
    pointer.set(((event.clientX - box.left) / box.width) * 2 - 1, -((event.clientY - box.top) / box.height) * 2 + 1);
    raycaster.setFromCamera(pointer, camera);
    const hit = raycaster.intersectObjects(items.filter((i) => i.session).map((i) => i.mesh))[0];
    if (hit) onSelect(hit.object.userData.sessionId);
  });

  const projected = new THREE.Vector3();
  let frame = 0;
  let running = true;
  function animate(time) {
    if (!running) return;
    frame = requestAnimationFrame(animate);
    const t = time / 1000;
    const width = container.clientWidth;
    const height = container.clientHeight;
    for (const item of items) {
      const data = item.mesh.userData || {};
      if (!reducedMotion && data.state === 'working') {
        item.mesh.position.y = data.baseY + Math.sin(t * 2 + data.phase) * 0.12;
        item.mesh.rotation.y = t * 0.6;
      }
      if (item.ring && !reducedMotion) {
        const pulse = 1 + (Math.sin(t * 3) + 1) * 0.12;
        item.ring.scale.set(pulse, pulse, 1);
      }
      projected.copy(item.mesh.position);
      projected.y += item.offset || 0;
      projected.project(camera);
      const visible = projected.z < 1;
      item.label.style.display = visible ? '' : 'none';
      item.label.style.left = ((projected.x + 1) / 2) * width + 'px';
      item.label.style.top = ((1 - projected.y) / 2) * height + 'px';
    }
    controls.update();
    renderer.render(scene, camera);
  }
  frame = requestAnimationFrame(animate);

  function fit() {
    const distance = Math.max(1, span / SPACING);
    camera.position.set(0, 7 + distance * 2, 11 + distance * 4);
    controls.target.set(0, 0, 0);
    controls.update();
  }

  return {
    update(machines, sessions) {
      const next = JSON.stringify([
        machines.map((m) => [m.name, m.relay, m.is_local]),
        sessions.map((s) => [s.session_id, s.state, s.machine, s.project, s.started_by_reachy]),
      ]);
      if (next === signature) return;
      const first = signature === '';
      signature = next;
      build(machines, sessions);
      renderer.domElement.setAttribute(
        'aria-label',
        '3D map: ' + machines.length + ' machines and ' + sessions.length + ' sessions. The table below has the same data.',
      );
      if (first) fit();
    },
    zoom(factor) {
      camera.position.sub(controls.target).multiplyScalar(factor).add(controls.target);
      controls.update();
    },
    fit,
    dispose() {
      running = false;
      cancelAnimationFrame(frame);
      observer.disconnect();
      clear();
      controls.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    },
  };
}
