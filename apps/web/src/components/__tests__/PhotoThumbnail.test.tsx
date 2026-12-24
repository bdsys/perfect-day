import { act, render, screen, waitFor } from "@testing-library/react";
import { PhotoThumbnail } from "../PhotoThumbnail";
import { api } from "../../lib/api";

jest.mock("../../lib/api");
const get = api.photos.get as jest.Mock;

type Seen = { isIntersecting: boolean }[];
let observers: { cb: (e: Seen) => void; options?: { rootMargin?: string }; disconnect: jest.Mock }[];
const move = (near: boolean) =>
  act(async () => observers[observers.length - 1].cb([{ isIntersecting: near }]));

beforeEach(() => {
  observers = [];
  get.mockReset();
  jest.spyOn(URL, "createObjectURL").mockReset().mockReturnValue("blob:first");
  jest.spyOn(URL, "revokeObjectURL").mockReset().mockImplementation(() => {});
  global.IntersectionObserver = jest.fn((cb, options) => {
    const disconnect = jest.fn();
    observers.push({ cb, options, disconnect });
    return { observe: jest.fn(), disconnect };
  }) as unknown as typeof IntersectionObserver;
});

it("asks for its picture only once it is near the screen, then shows it and lets go on unmount", async () => {
  get.mockResolvedValue(new Blob([new Uint8Array([0xff, 0xd8, 0xff])], { type: "image/jpeg" }));
  const { unmount, container } = render(<PhotoThumbnail photoId="test-id" alt="test photo" className="thumbnail" />);
  expect(observers[0].options?.rootMargin).toBe("600px");
  await move(false);
  expect(get).not.toHaveBeenCalled();
  // The box holds the picture's place meanwhile.
  expect(container.querySelector('.thumbnail[aria-busy="true"]')).not.toBeNull();

  await move(true);
  await waitFor(() => expect(screen.getByRole("img")).toHaveAttribute("src", "blob:first"));
  expect(get).toHaveBeenCalledWith("test-id", "thumb");
  expect(observers[0].disconnect).toHaveBeenCalled();

  unmount();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:first");
});

it("scrolled past before it arrives, it stays an empty box until it is near again", async () => {
  let arrive!: (b: Blob) => void;
  get.mockReturnValueOnce(new Promise<Blob>((r) => { arrive = r; })).mockResolvedValueOnce(new Blob(["a"]));
  render(<PhotoThumbnail photoId="a" alt="a" />);
  await move(true);
  await move(false);
  await act(async () => arrive(new Blob(["a"])));
  expect(screen.queryByRole("img")).toBeNull();
  await move(true);
  await waitFor(() => expect(screen.getByRole("img")).toBeInTheDocument());
});

it("row 61: switching photos shows the loading box, never the previous photo's revoked URL", async () => {
  get.mockResolvedValueOnce(new Blob(["a"])).mockReturnValueOnce(new Promise(() => {}));
  const { rerender, container } = render(<PhotoThumbnail photoId="a" alt="a" />);
  await move(true);
  await waitFor(() => expect(screen.getByRole("img")).toHaveAttribute("src", "blob:first"));
  rerender(<PhotoThumbnail photoId="b" alt="b" />);
  expect(screen.queryByRole("img")).toBeNull();
  expect(container.querySelector('[aria-busy="true"]')).not.toBeNull();
});
